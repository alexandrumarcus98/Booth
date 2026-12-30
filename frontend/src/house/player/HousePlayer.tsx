import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent as ReactPointerEvent,
} from 'react';
import {
  ChevronLeft,
  Ellipsis,
  Maximize,
  Minimize,
  Pause,
  Play,
  RotateCcw,
  RotateCw,
  Subtitles,
  Volume2,
  VolumeX,
} from 'lucide-react';
import { usePlayback } from '@/features/player/usePlayback';
import { onlineSubtitleLabel, subtitleOptionLabel } from '@/features/player/subtitles';
import { titleColourFor } from '@/house/home/homeModel';
import {
  CONTROLS_HIDE_DELAY_MS,
  computeBufferedPct,
  computePlayedPct,
  formatPlayerTime,
  resolvePlayerKeyAction,
  shouldHideControls,
  shouldShowMoreButton,
  type BufferedRange,
} from './controls';

export interface HousePlayerProps {
  itemId: string | null;
  title: string;
  titleColour: string;
  onClose: () => void;
}

type OpenMenu = 'none' | 'subtitles' | 'more';

function useIsPhone(): boolean {
  const [isPhone, setIsPhone] = useState<boolean>(() =>
    typeof window !== 'undefined' ? window.innerWidth <= 767 : false,
  );
  useEffect(() => {
    const mq = window.matchMedia('(max-width: 767px)');
    const sync = () => setIsPhone(mq.matches);
    sync();
    mq.addEventListener('change', sync);
    return () => mq.removeEventListener('change', sync);
  }, []);
  return isPhone;
}

function readBufferedRanges(video: HTMLVideoElement | null): BufferedRange[] {
  if (!video || !video.buffered) return [];
  const out: BufferedRange[] = [];
  for (let i = 0; i < video.buffered.length; i += 1) {
    out.push({ start: video.buffered.start(i), end: video.buffered.end(i) });
  }
  return out;
}

function isInteractiveTarget(el: Element | null): boolean {
  if (!el) return false;
  return Boolean(el.closest('button, a, summary, [role="button"], [role="menuitem"], input[type="range"]'));
}

export function HousePlayer({ itemId, title, titleColour, onClose }: HousePlayerProps) {
  const isPhone = useIsPhone();
  const rootRef = useRef<HTMLDivElement | null>(null);
  const controlsRef = useRef<HTMLDivElement | null>(null);
  const menuWrapRef = useRef<HTMLDivElement | null>(null);
  const subtitlesBtnRef = useRef<HTMLButtonElement | null>(null);
  const moreBtnRef = useRef<HTMLButtonElement | null>(null);
  const closedMenuOnDownRef = useRef(false);
  const hideTimerRef = useRef<number | undefined>(undefined);
  const lastActivityRef = useRef<number>(Date.now());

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

  const [playing, setPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [bufferedPct, setBufferedPct] = useState(0);
  const [volume, setVolume] = useState(1);
  const [muted, setMuted] = useState(false);
  const [fullscreen, setFullscreen] = useState(false);
  const [openMenu, setOpenMenu] = useState<OpenMenu>('none');
  const [keyboardFocus, setKeyboardFocus] = useState(false);
  const [controlsHidden, setControlsHidden] = useState(false);
  const [showOnlineSection, setShowOnlineSection] = useState(false);

  const menuOpen = openMenu !== 'none';

  const scheduleHide = useCallback(() => {
    window.clearTimeout(hideTimerRef.current);
    lastActivityRef.current = Date.now();
    if (!playing || menuOpen || keyboardFocus) {
      setControlsHidden(false);
      return;
    }
    hideTimerRef.current = window.setTimeout(() => {
      const idleMs = Date.now() - lastActivityRef.current;
      if (shouldHideControls({ playing, menuOpen, keyboardFocus, idleMs })) {
        setControlsHidden(true);
      }
    }, CONTROLS_HIDE_DELAY_MS);
  }, [keyboardFocus, menuOpen, playing]);

  const wakeControls = useCallback(() => {
    setControlsHidden(false);
    scheduleHide();
  }, [scheduleHide]);

  useEffect(() => {
    if (!itemId) return;
    if (!playing || menuOpen || keyboardFocus) {
      window.clearTimeout(hideTimerRef.current);
      setControlsHidden(false);
      return;
    }
    scheduleHide();
    return () => window.clearTimeout(hideTimerRef.current);
  }, [itemId, keyboardFocus, menuOpen, playing, scheduleHide]);

  // Reset UI-only state when switching items or reopening
  useEffect(() => {
    setPlaying(false);
    setCurrentTime(0);
    setDuration(0);
    setBufferedPct(0);
    setVolume(1);
    setMuted(false);
    setOpenMenu('none');
    setShowOnlineSection(false);
    setControlsHidden(false);
    setKeyboardFocus(false);
    closedMenuOnDownRef.current = false;
  }, [itemId]);

  // Track fullscreen changes
  useEffect(() => {
    const onFsChange = () => {
      setFullscreen(Boolean(document.fullscreenElement));
    };
    document.addEventListener('fullscreenchange', onFsChange);
    return () => document.removeEventListener('fullscreenchange', onFsChange);
  }, []);

  // Close open menu on outside pointer press and suppress the paired stage tap/click.
  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (e: PointerEvent) => {
      const target = e.target as Node | null;
      if (target && !menuWrapRef.current?.contains(target) && !controlsRef.current?.contains(target)) {
        closedMenuOnDownRef.current = true;
        setOpenMenu('none');
      }
    };
    window.addEventListener('pointerdown', onPointerDown);
    return () => window.removeEventListener('pointerdown', onPointerDown);
  }, [menuOpen]);

  // Move focus into popover menus when opened.
  useEffect(() => {
    if (openMenu === 'none') return;
    const first = menuWrapRef.current?.querySelector<HTMLElement>(
      'button:not(:disabled), a[href], input[type="file"]',
    );
    first?.focus({ preventScroll: true });
  }, [openMenu]);

  const togglePlay = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    if (video.paused) void video.play().catch(() => {});
    else video.pause();
    wakeControls();
  }, [videoRef, wakeControls]);

  const seekBy = useCallback(
    (delta: number) => {
      const video = videoRef.current;
      if (!video) return;
      const limit = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : Infinity;
      video.currentTime = Math.max(0, Math.min(limit, video.currentTime + delta));
      wakeControls();
    },
    [videoRef, wakeControls],
  );

  const toggleMute = useCallback(() => {
    const video = videoRef.current;
    if (!video) return;
    if (video.muted || video.volume === 0) {
      video.muted = false;
      if (video.volume === 0) {
        video.volume = 1;
        setVolume(1);
      }
      setMuted(false);
    } else {
      video.muted = true;
      setMuted(true);
    }
    wakeControls();
  }, [videoRef, wakeControls]);

  const toggleFullscreen = useCallback(() => {
    const video = videoRef.current as (HTMLVideoElement & { webkitEnterFullscreen?: () => void }) | null;
    if (document.fullscreenElement) {
      void document.exitFullscreen?.();
    } else if (rootRef.current?.requestFullscreen) {
      void rootRef.current.requestFullscreen().catch(() => {
        video?.webkitEnterFullscreen?.();
      });
    } else {
      video?.webkitEnterFullscreen?.();
    }
    wakeControls();
  }, [videoRef, wakeControls]);

  // Keyboard shortcuts
  useEffect(() => {
    if (!itemId) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const target = e.target as HTMLElement | null;
      const action = resolvePlayerKeyAction(e.key, {
        targetTag: target?.tagName,
        targetIsControl: isInteractiveTarget(target),
        menuOpen,
      });
      if (action === 'passthrough') return;

      e.preventDefault();
      wakeControls();
      switch (action) {
        case 'close-menu': {
          const trigger = openMenu === 'subtitles' ? subtitlesBtnRef.current : moreBtnRef.current;
          setOpenMenu('none');
          trigger?.focus({ preventScroll: true });
          break;
        }
        case 'close-player':
          handleClose();
          break;
        case 'toggle-play':
          togglePlay();
          break;
        case 'seek-back-10':
          seekBy(-10);
          break;
        case 'seek-forward-10':
          seekBy(10);
          break;
        case 'seek-back-30':
          seekBy(-30);
          break;
        case 'seek-forward-30':
          seekBy(30);
          break;
        case 'toggle-mute':
          toggleMute();
          break;
        case 'toggle-fullscreen':
          toggleFullscreen();
          break;
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [handleClose, itemId, menuOpen, openMenu, seekBy, toggleFullscreen, toggleMute, togglePlay, wakeControls]);

  // Keep keyboardFocus true only for focus-visible keyboard navigation (not mouse clicks).
  const handleControlsFocusIn = useCallback((e: React.FocusEvent<HTMLElement>) => {
    const target = e.target as HTMLElement;
    const visible = typeof target.matches === 'function' && target.matches(':focus-visible');
    setKeyboardFocus(visible);
    if (visible) setControlsHidden(false);
  }, []);

  const handleControlsFocusOut = useCallback((e: React.FocusEvent<HTMLElement>) => {
    const next = e.relatedTarget as HTMLElement | null;
    if (!next || !e.currentTarget.contains(next)) {
      setKeyboardFocus(false);
      return;
    }
    const visible = typeof next.matches === 'function' && next.matches(':focus-visible');
    setKeyboardFocus(visible);
  }, []);

  const handleStagePointerUp = useCallback(
    (e: ReactPointerEvent<HTMLVideoElement>) => {
      if (closedMenuOnDownRef.current) {
        closedMenuOnDownRef.current = false;
        return;
      }
      if (e.pointerType === 'touch' || isPhone) {
        const nextHidden = !controlsHidden;
        setControlsHidden(nextHidden);
        if (!nextHidden) scheduleHide();
      } else {
        togglePlay();
      }
    },
    [controlsHidden, isPhone, scheduleHide, togglePlay],
  );

  // Move focus into the player dialog on open, lock background scroll, and
  // restore both on close so Space never re-triggers the opener button.
  useEffect(() => {
    if (!itemId) return;
    const prevFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    rootRef.current?.focus({ preventScroll: true });
    return () => {
      document.body.style.overflow = prevOverflow;
      if (prevFocus && prevFocus.isConnected) prevFocus.focus({ preventScroll: true });
    };
  }, [itemId]);

  if (!itemId) return null;

  const playedPct = computePlayedPct(currentTime, duration);
  const displayTitle = manifest?.title || title;
  const qualityLabel = manifest?.resolution?.trim() || null;
  const hasExternalLinks = Boolean(manifest?.vlc_url || manifest?.mpv_url || manifest?.infuse_url);
  const hasAudioChoices = audioTracks.length > 1;
  const showMore = shouldShowMoreButton({ isPhone, hasAudioChoices, hasExternalLinks });
  const hasSavedOrFileSub = subtitleChoice !== 'off';
  const isAdult = Boolean(manifest?.is_adult);
  const resolvedColour = isAdult ? titleColourFor(displayTitle, null) : titleColour;

  const playerStyle = { '--title-colour': resolvedColour } as CSSProperties;

  return (
    <div
      ref={rootRef}
      tabIndex={-1}
      className={`hl-player${controlsHidden ? ' is-controls-hidden' : ''}`}
      style={playerStyle}
      role="dialog"
      aria-modal="true"
      aria-label={`Player: ${displayTitle}`}
      onPointerMove={(e) => {
        if (e.pointerType !== 'touch') wakeControls();
      }}
    >
      <video
        ref={videoRef}
        className="hl-player-video"
        playsInline
        onPointerUp={handleStagePointerUp}
        onPlay={() => setPlaying(true)}
        onPlaying={() => setPlaying(true)}
        onPause={() => {
          setPlaying(false);
          void saveProgress(true);
        }}
        onEnded={() => {
          setPlaying(false);
          void saveProgress(true);
        }}
        onLoadedMetadata={(e) => {
          const v = e.currentTarget;
          setDuration(Number.isFinite(v.duration) ? v.duration : 0);
          setBufferedPct(computeBufferedPct(readBufferedRanges(v), v.currentTime, v.duration));
        }}
        onDurationChange={(e) => {
          const v = e.currentTarget;
          setDuration(Number.isFinite(v.duration) ? v.duration : 0);
        }}
        onTimeUpdate={(e) => {
          const v = e.currentTarget;
          setCurrentTime(v.currentTime);
          setBufferedPct(computeBufferedPct(readBufferedRanges(v), v.currentTime, v.duration));
          void saveProgress(false);
        }}
        onProgress={(e) => {
          const v = e.currentTarget;
          setBufferedPct(computeBufferedPct(readBufferedRanges(v), v.currentTime, v.duration));
        }}
        onVolumeChange={(e) => {
          setVolume(e.currentTarget.volume);
          setMuted(e.currentTarget.muted);
        }}
      >
        {subtitleUrl ? (
          <track kind="subtitles" src={subtitleUrl} label={subtitleLabel || 'Subtitles'} default />
        ) : null}
      </video>

      {/* Top-left back + film name (hides with controls) */}
      <header
        className="hl-player-top"
        onFocusCapture={handleControlsFocusIn}
        onBlurCapture={handleControlsFocusOut}
      >
        <button type="button" className="hl-player-back" onClick={handleClose}>
          <ChevronLeft size={18} strokeWidth={1.6} aria-hidden="true" />
          <span className="hl-player-title">{displayTitle}</span>
        </button>
        {usingDirectFallback ? <span className="hl-player-tag">Direct fallback</span> : null}
      </header>

      {/* Persistent status and error notices: NEVER hide with controls */}
      <div className="hl-player-notices">
        {manifest?.dv_profile_notice ? (
          <div className="hl-player-notice hl-player-notice--warn" role="status">
            Dolby Vision release detected. If colors look green/purple in browser playback, open in an external player
            (MPV / VLC / Infuse).
          </div>
        ) : null}

        {error ? (
          <div className="hl-player-notice hl-player-notice--error" role="alert">
            {error}
          </div>
        ) : null}

        {manifest?.downloading ? (
          <div className="hl-player-notice" role="status">
            Still downloading ({manifest.download_progress ?? 0}% done, {manifest.playable_progress ?? 0}% playable from
            the start). It downloads in order, so playback pauses only if you catch up with it.
          </div>
        ) : null}

        {waitingNote ? (
          <div className="hl-player-notice" role="status">
            {waitingNote}
          </div>
        ) : null}

        {silentAudio ? (
          <div className="hl-player-notice hl-player-notice--error" role="alert">
            <span>No sound: this file's audio is probably Dolby or DTS, which browsers can't decode.</span>
            {manifest?.hls_configured && usingDirectFallback ? (
              <button type="button" className="hl-player-notice-btn" onClick={retryJellyfinHls}>
                Try Jellyfin's converted stream
              </button>
            ) : manifest?.vlc_url ? (
              <span>
                Open it in VLC or Infuse under More
                {manifest.downloading ? ', or wait until it finishes so Jellyfin can convert the audio' : ''}.
              </span>
            ) : manifest?.downloading ? (
              <span>Wait until it finishes downloading so Jellyfin can convert the audio.</span>
            ) : null}
          </div>
        ) : null}

        {subtitleNotice ? (
          <div className="hl-player-notice hl-player-notice--error" role="alert">
            {subtitleNotice}
          </div>
        ) : null}

        {loading ? (
          <div className="hl-player-notice" role="status">
            Preparing stream…
          </div>
        ) : null}
      </div>

      {/* Popover menus (Subtitles / More) */}
      {openMenu !== 'none' ? (
        <div
          ref={menuWrapRef}
          className="hl-player-menu"
          role="dialog"
          aria-label={openMenu === 'subtitles' ? 'Subtitles menu' : 'More options'}
        >
          {openMenu === 'subtitles' ? (
            <div className="hl-player-menu-inner">
              <div className="hl-player-menu-head">Subtitles</div>
              {subtitleNotice ? (
                <div className="hl-player-menu-note hl-player-menu-note--error" role="alert">
                  {subtitleNotice}
                </div>
              ) : null}
              <button
                type="button"
                className={`hl-player-menu-item${subtitleChoice === 'off' ? ' is-active' : ''}`}
                onClick={() => handleSubtitleChoice('off')}
              >
                <span>Off</span>
                {subtitleChoice === 'off' ? <span className="hl-player-menu-state">On</span> : null}
              </button>

              {subtitleTracks.map((track) => {
                const active = subtitleChoice === track.id;
                return (
                  <button
                    key={track.id}
                    type="button"
                    disabled={track.status === 'failed'}
                    className={`hl-player-menu-item${active ? ' is-active' : ''}`}
                    onClick={() => handleSubtitleChoice(track.id)}
                  >
                    <span>{subtitleOptionLabel(track)}</span>
                    <span className="hl-player-menu-state">
                      {active ? 'On' : track.source === 'file' ? 'Saved' : ''}
                    </span>
                  </button>
                );
              })}

              {subtitleChoice === 'local' ? (
                <button type="button" className="hl-player-menu-item is-active" onClick={() => setOpenMenu('none')}>
                  <span>{subtitleLabel || 'Loaded file'}</span>
                  <span className="hl-player-menu-state">On</span>
                </button>
              ) : null}

              {!isAdult ? (
                <button
                  type="button"
                  className="hl-player-menu-item hl-player-menu-item--action"
                  onClick={() => setShowOnlineSection((v) => !v)}
                >
                  <span>Find another language</span>
                  <span className="hl-player-menu-state">{online.loading ? '…' : ''}</span>
                </button>
              ) : null}

              {!isAdult && showOnlineSection ? (
                <div className="hl-player-menu-section">
                  {online.loading ? (
                    <p className="hl-player-menu-note">Looking for online subtitles…</p>
                  ) : !online.enabled ? (
                    <p className="hl-player-menu-note">Online subtitles are turned off.</p>
                  ) : online.hits.length === 0 ? (
                    <p className="hl-player-menu-note">No online subtitles found.</p>
                  ) : (
                    online.hits.slice(0, 8).map((hit) => {
                      const val = `os:${hit.file_id}`;
                      const active = subtitleChoice === val;
                      return (
                        <button
                          key={hit.file_id}
                          type="button"
                          className={`hl-player-menu-item${active ? ' is-active' : ''}`}
                          onClick={() => handleSubtitleChoice(val)}
                        >
                          <span>{onlineSubtitleLabel(hit)}</span>
                          {active ? <span className="hl-player-menu-state">On</span> : null}
                        </button>
                      );
                    })
                  )}
                </div>
              ) : null}

              {hasSavedOrFileSub && subtitleRaw ? (
                <div className="hl-player-menu-timing">
                  <button
                    type="button"
                    className="hl-player-timing-btn"
                    onClick={() => shiftSubtitleOffset(-0.5)}
                  >
                    Earlier
                  </button>
                  <span className="hl-player-timing-val">
                    {subtitleOffset >= 0 ? `+${subtitleOffset}s` : `${subtitleOffset}s`}
                  </span>
                  <button
                    type="button"
                    className="hl-player-timing-btn"
                    onClick={() => shiftSubtitleOffset(0.5)}
                  >
                    Later
                  </button>
                </div>
              ) : null}

              <label className="hl-player-menu-item hl-player-menu-item--file">
                <span>Use a file</span>
                <input
                  type="file"
                  accept=".vtt,.srt"
                  className="sr-only"
                  onChange={(e) => {
                    handleSubtitleFile(e.target.files?.[0]);
                    e.currentTarget.value = '';
                    setOpenMenu('none');
                  }}
                />
              </label>
            </div>
          ) : (
            <div className="hl-player-menu-inner">
              <div className="hl-player-menu-head">More</div>
              {hasAudioChoices ? (
                <div className="hl-player-menu-section">
                  <div className="hl-player-menu-label">Audio</div>
                  {audioTracks.map((trk, idx) => {
                    const active = activeAudioTrack === idx;
                    return (
                      <button
                        key={trk.id ?? idx}
                        type="button"
                        className={`hl-player-menu-item${active ? ' is-active' : ''}`}
                        onClick={() => selectAudioTrack(idx)}
                      >
                        <span>{trk.name || trk.lang || `Track ${idx + 1}`}</span>
                        {active ? <span className="hl-player-menu-state">On</span> : null}
                      </button>
                    );
                  })}
                </div>
              ) : null}

              {hasExternalLinks ? (
                <div className="hl-player-menu-section">
                  <div className="hl-player-menu-label">Open in</div>
                  {manifest?.vlc_url ? (
                    <a href={manifest.vlc_url} className="hl-player-menu-item">
                      VLC
                    </a>
                  ) : null}
                  {manifest?.mpv_url ? (
                    <a href={manifest.mpv_url} className="hl-player-menu-item">
                      MPV
                    </a>
                  ) : null}
                  {manifest?.infuse_url ? (
                    <a href={manifest.infuse_url} className="hl-player-menu-item">
                      Infuse
                    </a>
                  ) : null}
                </div>
              ) : null}

              {!isPhone ? (
                <div className="hl-player-menu-section">
                  <div className="hl-player-menu-label">Shortcuts</div>
                  <p className="hl-player-menu-note">
                    Space Play/Pause · ←/→ ±10s · J/L ±30s · M Mute · F Fullscreen · Esc Close
                  </p>
                </div>
              ) : null}
            </div>
          )}
        </div>
      ) : null}

      {/* Bottom controls */}
      <div
        ref={controlsRef}
        className="hl-player-controls"
        onFocusCapture={handleControlsFocusIn}
        onBlurCapture={handleControlsFocusOut}
      >
        <div className="hl-player-scrub">
          <div className="hl-player-track" aria-hidden="true">
            <div className="hl-player-buffered" style={{ width: `${bufferedPct}%` }} />
            <div className="hl-player-played" style={{ width: `${playedPct}%` }} />
          </div>
          <input
            type="range"
            className="hl-player-range"
            min={0}
            max={duration > 0 ? duration : 0}
            step={0.1}
            value={Math.min(currentTime, duration > 0 ? duration : 0)}
            aria-label="Seek"
            aria-valuetext={`${formatPlayerTime(currentTime)} of ${formatPlayerTime(duration)}`}
            onChange={(e) => {
              const next = Number(e.target.value);
              const video = videoRef.current;
              if (video && Number.isFinite(next)) {
                video.currentTime = next;
                setCurrentTime(next);
              }
              wakeControls();
            }}
          />
        </div>

        <div className="hl-player-row">
          <div className="hl-player-group">
            <button
              type="button"
              className="hl-player-btn"
              onClick={togglePlay}
              aria-label={playing ? 'Pause' : 'Play'}
            >
              {playing ? (
                <Pause size={18} strokeWidth={1.6} aria-hidden="true" />
              ) : (
                <Play size={18} strokeWidth={1.6} aria-hidden="true" />
              )}
              <span className="hl-player-btn-label">{playing ? 'Pause' : 'Play'}</span>
            </button>

            <button
              type="button"
              className="hl-player-btn"
              onClick={() => seekBy(-10)}
              aria-label="Back 10 seconds"
            >
              <RotateCcw size={16} strokeWidth={1.6} aria-hidden="true" />
              <span>-10</span>
            </button>

            <button
              type="button"
              className="hl-player-btn"
              onClick={() => seekBy(10)}
              aria-label="Forward 10 seconds"
            >
              <RotateCw size={16} strokeWidth={1.6} aria-hidden="true" />
              <span>+10</span>
            </button>

            <span className="hl-player-time">
              {formatPlayerTime(currentTime)} / {formatPlayerTime(duration)}
            </span>

            <div className="hl-player-volume">
              <button
                type="button"
                className="hl-player-btn hl-player-btn--icon"
                onClick={toggleMute}
                aria-label={muted || volume === 0 ? 'Unmute' : 'Mute'}
              >
                {muted || volume === 0 ? (
                  <VolumeX size={18} strokeWidth={1.6} aria-hidden="true" />
                ) : (
                  <Volume2 size={18} strokeWidth={1.6} aria-hidden="true" />
                )}
              </button>
              <input
                type="range"
                className="hl-player-vol-range"
                min={0}
                max={1}
                step={0.05}
                value={muted ? 0 : volume}
                aria-label="Volume"
                onChange={(e) => {
                  const next = Number(e.target.value);
                  const video = videoRef.current;
                  if (video) {
                    video.volume = next;
                    video.muted = next === 0;
                    setVolume(next);
                    setMuted(next === 0);
                  }
                  wakeControls();
                }}
              />
            </div>
          </div>

          <div className="hl-player-group">
            <button
              ref={subtitlesBtnRef}
              type="button"
              className={`hl-player-btn${openMenu === 'subtitles' ? ' is-open' : ''}`}
              aria-expanded={openMenu === 'subtitles'}
              aria-label="Subtitles"
              onClick={() => setOpenMenu((m) => (m === 'subtitles' ? 'none' : 'subtitles'))}
            >
              <Subtitles size={18} strokeWidth={1.6} aria-hidden="true" />
              <span className="hl-player-btn-label">Subtitles</span>
            </button>

            {qualityLabel ? <span className="hl-player-quality">{qualityLabel}</span> : null}

            {showMore ? (
              <button
                ref={moreBtnRef}
                type="button"
                className={`hl-player-btn${openMenu === 'more' ? ' is-open' : ''}`}
                aria-expanded={openMenu === 'more'}
                aria-label="More"
                onClick={() => setOpenMenu((m) => (m === 'more' ? 'none' : 'more'))}
              >
                <Ellipsis size={18} strokeWidth={1.6} aria-hidden="true" />
                <span className="hl-player-btn-label">More</span>
              </button>
            ) : null}

            <button
              type="button"
              className="hl-player-btn"
              onClick={toggleFullscreen}
              aria-label={fullscreen ? 'Exit full screen' : 'Full screen'}
            >
              {fullscreen ? (
                <Minimize size={18} strokeWidth={1.6} aria-hidden="true" />
              ) : (
                <Maximize size={18} strokeWidth={1.6} aria-hidden="true" />
              )}
              <span className="hl-player-btn-label">{fullscreen ? 'Exit' : 'Full screen'}</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

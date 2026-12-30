export const CONTROLS_HIDE_DELAY_MS = 3000;

export interface ControlsHideInput {
  playing: boolean;
  menuOpen: boolean;
  keyboardFocus: boolean;
  idleMs: number;
}

export function shouldHideControls({
  playing,
  menuOpen,
  keyboardFocus,
  idleMs,
}: ControlsHideInput): boolean {
  if (!playing || menuOpen || keyboardFocus) return false;
  return idleMs >= CONTROLS_HIDE_DELAY_MS;
}

export type PlayerKeyAction =
  | 'close-menu'
  | 'close-player'
  | 'toggle-play'
  | 'seek-back-10'
  | 'seek-forward-10'
  | 'seek-back-30'
  | 'seek-forward-30'
  | 'toggle-mute'
  | 'toggle-fullscreen'
  | 'passthrough';

export interface PlayerKeyContext {
  targetTag?: string;
  targetIsControl?: boolean;
  menuOpen?: boolean;
}

export function resolvePlayerKeyAction(key: string, ctx: PlayerKeyContext): PlayerKeyAction {
  const tag = (ctx.targetTag || '').toLowerCase();
  const inTextField = tag === 'input' || tag === 'textarea' || tag === 'select';

  if (key === 'Escape') {
    return ctx.menuOpen ? 'close-menu' : 'close-player';
  }
  if (inTextField) return 'passthrough';

  switch (key) {
    case ' ':
      return ctx.targetIsControl ? 'passthrough' : 'toggle-play';
    case 'ArrowLeft':
      return 'seek-back-10';
    case 'ArrowRight':
      return 'seek-forward-10';
    case 'j':
    case 'J':
      return 'seek-back-30';
    case 'l':
    case 'L':
      return 'seek-forward-30';
    case 'm':
    case 'M':
      return 'toggle-mute';
    case 'f':
    case 'F':
      return 'toggle-fullscreen';
    default:
      return 'passthrough';
  }
}

export function formatPlayerTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '0:00';
  const total = Math.floor(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) {
    return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  }
  return `${m}:${String(s).padStart(2, '0')}`;
}

export function computePlayedPct(currentTime: number, duration: number): number {
  if (!Number.isFinite(currentTime) || !Number.isFinite(duration) || duration <= 0) return 0;
  return Math.max(0, Math.min(100, (currentTime / duration) * 100));
}

export interface BufferedRange {
  start: number;
  end: number;
}

export function computeBufferedPct(
  ranges: ReadonlyArray<BufferedRange>,
  currentTime: number,
  duration: number,
): number {
  if (!Number.isFinite(duration) || duration <= 0 || ranges.length === 0) return 0;
  const pos = Number.isFinite(currentTime) && currentTime > 0 ? currentTime : 0;
  let end = 0;
  for (const r of ranges) {
    if (r.start <= pos + 0.5 && r.end >= pos) {
      end = Math.max(end, r.end);
    }
  }
  return Math.max(0, Math.min(100, (end / duration) * 100));
}

export function shouldShowMoreButton(input: {
  isPhone: boolean;
  hasAudioChoices: boolean;
  hasExternalLinks: boolean;
}): boolean {
  if (!input.isPhone) return true;
  return input.hasAudioChoices || input.hasExternalLinks;
}

import { describe, expect, it } from 'vitest';
import {
  CONTROLS_HIDE_DELAY_MS,
  computeBufferedPct,
  computePlayedPct,
  formatPlayerTime,
  resolvePlayerKeyAction,
  shouldHideControls,
  shouldShowMoreButton,
} from './controls';

describe('shouldHideControls', () => {
  it('hides only after 3s of inactivity while playing with no menu or keyboard focus', () => {
    expect(CONTROLS_HIDE_DELAY_MS).toBe(3000);
    expect(
      shouldHideControls({ playing: true, menuOpen: false, keyboardFocus: false, idleMs: 2999 }),
    ).toBe(false);
    expect(
      shouldHideControls({ playing: true, menuOpen: false, keyboardFocus: false, idleMs: 3000 }),
    ).toBe(true);
  });

  it('stays visible while paused, while a menu is open, or while keyboard focus is on controls', () => {
    expect(
      shouldHideControls({ playing: false, menuOpen: false, keyboardFocus: false, idleMs: 10_000 }),
    ).toBe(false);
    expect(
      shouldHideControls({ playing: true, menuOpen: true, keyboardFocus: false, idleMs: 10_000 }),
    ).toBe(false);
    expect(
      shouldHideControls({ playing: true, menuOpen: false, keyboardFocus: true, idleMs: 10_000 }),
    ).toBe(false);
  });
});

describe('resolvePlayerKeyAction', () => {
  it('closes an open menu on Escape before closing the player', () => {
    expect(resolvePlayerKeyAction('Escape', { menuOpen: true })).toBe('close-menu');
    expect(resolvePlayerKeyAction('Escape', { menuOpen: false })).toBe('close-player');
    expect(resolvePlayerKeyAction('Escape', { targetTag: 'input', menuOpen: true })).toBe('close-menu');
    expect(resolvePlayerKeyAction('Escape', { targetTag: 'input', menuOpen: false })).toBe('close-player');
  });

  it('passes Space through when a control has focus and toggles play otherwise', () => {
    expect(resolvePlayerKeyAction(' ', { targetIsControl: true })).toBe('passthrough');
    expect(resolvePlayerKeyAction(' ', { targetTag: 'button', targetIsControl: true })).toBe('passthrough');
    expect(resolvePlayerKeyAction(' ', { targetIsControl: false })).toBe('toggle-play');
  });

  it('ignores non-Escape shortcuts inside text fields', () => {
    for (const tag of ['input', 'textarea', 'select']) {
      expect(resolvePlayerKeyAction(' ', { targetTag: tag })).toBe('passthrough');
      expect(resolvePlayerKeyAction('f', { targetTag: tag })).toBe('passthrough');
      expect(resolvePlayerKeyAction('ArrowLeft', { targetTag: tag })).toBe('passthrough');
    }
  });

  it('maps seek, mute, and fullscreen keys', () => {
    expect(resolvePlayerKeyAction('ArrowLeft', {})).toBe('seek-back-10');
    expect(resolvePlayerKeyAction('ArrowRight', {})).toBe('seek-forward-10');
    expect(resolvePlayerKeyAction('j', {})).toBe('seek-back-30');
    expect(resolvePlayerKeyAction('J', {})).toBe('seek-back-30');
    expect(resolvePlayerKeyAction('l', {})).toBe('seek-forward-30');
    expect(resolvePlayerKeyAction('L', {})).toBe('seek-forward-30');
    expect(resolvePlayerKeyAction('m', {})).toBe('toggle-mute');
    expect(resolvePlayerKeyAction('M', {})).toBe('toggle-mute');
    expect(resolvePlayerKeyAction('f', {})).toBe('toggle-fullscreen');
    expect(resolvePlayerKeyAction('F', {})).toBe('toggle-fullscreen');
    expect(resolvePlayerKeyAction('q', {})).toBe('passthrough');
  });
});

describe('formatPlayerTime', () => {
  it('formats zero, minutes, and hours cleanly', () => {
    expect(formatPlayerTime(0)).toBe('0:00');
    expect(formatPlayerTime(-5)).toBe('0:00');
    expect(formatPlayerTime(Number.NaN)).toBe('0:00');
    expect(formatPlayerTime(65)).toBe('1:05');
    expect(formatPlayerTime(51 * 60)).toBe('51:00');
    expect(formatPlayerTime(2 * 3600 + 33 * 60)).toBe('2:33:00');
    expect(formatPlayerTime(3605)).toBe('1:00:05');
  });
});

describe('computePlayedPct and computeBufferedPct', () => {
  it('computes safe percentages clamped to 0..100', () => {
    expect(computePlayedPct(50, 200)).toBe(25);
    expect(computePlayedPct(250, 200)).toBe(100);
    expect(computePlayedPct(10, 0)).toBe(0);

    const ranges = [
      { start: 0, end: 60 },
      { start: 100, end: 180 },
    ];
    expect(computeBufferedPct(ranges, 20, 200)).toBe(30);
    expect(computeBufferedPct(ranges, 120, 200)).toBe(90);
    expect(computeBufferedPct(ranges, 80, 200)).toBe(0);
    expect(computeBufferedPct([], 10, 200)).toBe(0);
    expect(computeBufferedPct(ranges, 10, 0)).toBe(0);
  });
});

describe('shouldShowMoreButton', () => {
  it('always shows on desktop and only when needed on phones', () => {
    expect(
      shouldShowMoreButton({ isPhone: false, hasAudioChoices: false, hasExternalLinks: false }),
    ).toBe(true);
    expect(
      shouldShowMoreButton({ isPhone: true, hasAudioChoices: false, hasExternalLinks: false }),
    ).toBe(false);
    expect(
      shouldShowMoreButton({ isPhone: true, hasAudioChoices: true, hasExternalLinks: false }),
    ).toBe(true);
    expect(
      shouldShowMoreButton({ isPhone: true, hasAudioChoices: false, hasExternalLinks: true }),
    ).toBe(true);
  });
});

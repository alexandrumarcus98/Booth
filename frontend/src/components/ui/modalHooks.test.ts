import { afterEach, describe, expect, it, vi } from 'vitest';
import { releaseStuckBodyPointerEvents } from './modalHooks';

describe('releaseStuckBodyPointerEvents', () => {
  const createBody = (pointerEvents: string, scrollLocked: boolean) => ({
    style: { pointerEvents },
    hasAttribute: (name: string) => name === 'data-scroll-locked' && scrollLocked,
    removeAttribute: vi.fn(),
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('clears stale pointer-events: none and scroll-lock when no open layers remain', () => {
    const body = createBody('none', true);
    vi.stubGlobal('document', {
      body,
      querySelector: () => null,
    });
    releaseStuckBodyPointerEvents();
    expect(body.style.pointerEvents).toBe('');
    expect(body.removeAttribute).toHaveBeenCalledWith('data-scroll-locked');
  });

  it('leaves body untouched when a dialog or menu is still open', () => {
    const body = createBody('none', true);
    vi.stubGlobal('document', {
      body,
      querySelector: () => ({}),
    });
    releaseStuckBodyPointerEvents();
    expect(body.style.pointerEvents).toBe('none');
    expect(body.removeAttribute).not.toHaveBeenCalled();
  });
});

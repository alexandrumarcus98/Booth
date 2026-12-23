import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  DEFAULT_SUBTITLE_LANG,
  SUBTITLE_LANG_STORAGE_KEY,
  getPreferredSubtitleLang,
  setPreferredSubtitleLang,
} from './subtitlePrefs';

function createMemoryStorage() {
  const store = new Map<string, string>();
  return {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => {
      store.set(key, value);
    },
    removeItem: (key: string) => {
      store.delete(key);
    },
  };
}

describe('subtitlePrefs', () => {
  let storage: ReturnType<typeof createMemoryStorage>;

  beforeEach(() => {
    storage = createMemoryStorage();
    vi.stubGlobal('window', { localStorage: storage });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('defaults to English when unset or invalid', () => {
    expect(getPreferredSubtitleLang()).toBe(DEFAULT_SUBTITLE_LANG);
    storage.setItem(SUBTITLE_LANG_STORAGE_KEY, 'xx-invalid');
    expect(getPreferredSubtitleLang()).toBe(DEFAULT_SUBTITLE_LANG);
  });

  it('persists valid language codes and ignores invalid ones', () => {
    setPreferredSubtitleLang('RO');
    expect(getPreferredSubtitleLang()).toBe('ro');

    setPreferredSubtitleLang('zz');
    expect(getPreferredSubtitleLang()).toBe('ro');
  });

  it('defaults to English when window is unavailable', () => {
    vi.unstubAllGlobals();
    expect(getPreferredSubtitleLang()).toBe(DEFAULT_SUBTITLE_LANG);
  });
});

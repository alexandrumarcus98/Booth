import { afterEach, describe, expect, it, vi } from 'vitest';
import lookReducer, {
  LOOK_STORAGE_KEY,
  applyLook,
  readStoredLook,
  setLook,
  toggleLook,
} from './lookSlice';

const originalLocalStorage = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
const originalDocument = Object.getOwnPropertyDescriptor(globalThis, 'document');

function restoreGlobals() {
  if (originalLocalStorage) {
    Object.defineProperty(globalThis, 'localStorage', originalLocalStorage);
  } else {
    Reflect.deleteProperty(globalThis, 'localStorage');
  }
  if (originalDocument) {
    Object.defineProperty(globalThis, 'document', originalDocument);
  } else {
    Reflect.deleteProperty(globalThis, 'document');
  }
}

function makeMockStorage(initial: Record<string, string> = {}) {
  const data = new Map<string, string>(Object.entries(initial));
  return {
    data,
    getItem: vi.fn((key: string) => data.get(key) ?? null),
    setItem: vi.fn((key: string, value: string) => {
      data.set(key, value);
    }),
  };
}

function makeMockDocument() {
  const classes = new Set<string>();
  return {
    classes,
    documentElement: {
      classList: {
        toggle: vi.fn((name: string, force?: boolean) => {
          const shouldAdd = force ?? !classes.has(name);
          if (shouldAdd) classes.add(name);
          else classes.delete(name);
          return shouldAdd;
        }),
      },
    },
  };
}

afterEach(() => {
  restoreGlobals();
  vi.restoreAllMocks();
});

describe('lookSlice', () => {
  it('defaults to classic when nothing or an unknown value is stored', () => {
    Object.defineProperty(globalThis, 'localStorage', {
      value: makeMockStorage(),
      configurable: true,
    });
    expect(readStoredLook()).toBe('classic');

    Object.defineProperty(globalThis, 'localStorage', {
      value: makeMockStorage({ [LOOK_STORAGE_KEY]: 'something-else' }),
      configurable: true,
    });
    expect(readStoredLook()).toBe('classic');
  });

  it('reads house when persisted', () => {
    Object.defineProperty(globalThis, 'localStorage', {
      value: makeMockStorage({ [LOOK_STORAGE_KEY]: 'house' }),
      configurable: true,
    });
    expect(readStoredLook()).toBe('house');
  });

  it('falls back to classic when localStorage throws', () => {
    Object.defineProperty(globalThis, 'localStorage', {
      value: {
        getItem: () => {
          throw new Error('blocked');
        },
        setItem: () => {
          throw new Error('blocked');
        },
      },
      configurable: true,
    });
    expect(readStoredLook()).toBe('classic');
    expect(() => applyLook('house', false)).not.toThrow();
  });

  it('toggles html.house only when active and look === house, and persists choice', () => {
    const storage = makeMockStorage();
    const doc = makeMockDocument();
    Object.defineProperty(globalThis, 'localStorage', { value: storage, configurable: true });
    Object.defineProperty(globalThis, 'document', { value: doc, configurable: true });

    applyLook('house', false);
    expect(doc.classes.has('house')).toBe(false);
    expect(storage.setItem).toHaveBeenCalledWith(LOOK_STORAGE_KEY, 'house');

    applyLook('house', true);
    expect(doc.classes.has('house')).toBe(true);

    applyLook('classic', true);
    expect(doc.classes.has('house')).toBe(false);
    expect(storage.setItem).toHaveBeenLastCalledWith(LOOK_STORAGE_KEY, 'classic');

    applyLook('house', true, false);
    expect(doc.classes.has('house')).toBe(true);
    expect(storage.setItem).toHaveBeenCalledTimes(3);
  });

  it('handles setLook and toggleLook actions', () => {
    expect(lookReducer({ mode: 'classic' }, toggleLook())).toEqual({ mode: 'house' });
    expect(lookReducer({ mode: 'house' }, toggleLook())).toEqual({ mode: 'classic' });
    expect(lookReducer({ mode: 'classic' }, setLook('house'))).toEqual({ mode: 'house' });
  });
});

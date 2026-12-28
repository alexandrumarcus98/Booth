import { describe, expect, it } from 'vitest';
import {
  formatVaultMinutes,
  groupSuggestions,
  offlineNotice,
  shouldFocusSearchOnSlash,
} from './shellModel';

describe('formatVaultMinutes', () => {
  it('shows < 1m below 60 seconds and whole minutes above', () => {
    expect(formatVaultMinutes(0)).toBe('< 1m');
    expect(formatVaultMinutes(-5)).toBe('< 1m');
    expect(formatVaultMinutes(59)).toBe('< 1m');
    expect(formatVaultMinutes(60)).toBe('1m');
    expect(formatVaultMinutes(1745)).toBe('29m');
  });
});

describe('offlineNotice', () => {
  it('returns null when all services are connected or missing', () => {
    expect(offlineNotice(null)).toBeNull();
    expect(offlineNotice([])).toBeNull();
    expect(offlineNotice([{ name: 'Prowlarr', connected: true }])).toBeNull();
  });

  it('formats 1, 2, or 3+ offline services in plain words', () => {
    expect(offlineNotice([{ name: 'Prowlarr', connected: false }])).toBe('Prowlarr is offline');
    expect(
      offlineNotice([
        { name: 'Prowlarr', connected: false },
        { name: 'Radarr', connected: false },
        { name: 'Sonarr', connected: true },
      ]),
    ).toBe('Prowlarr and Radarr are offline');
    expect(
      offlineNotice([
        { name: 'Prowlarr', connected: false },
        { name: 'Radarr', connected: false },
        { name: 'Sonarr', connected: false },
      ]),
    ).toBe('Prowlarr, Radarr and Sonarr are offline');
  });
});

describe('shouldFocusSearchOnSlash', () => {
  const target = (obj: Record<string, unknown>) => obj as unknown as EventTarget;

  it('ignores form fields and contenteditable targets', () => {
    expect(shouldFocusSearchOnSlash(target({ tagName: 'INPUT' }))).toBe(false);
    expect(shouldFocusSearchOnSlash(target({ tagName: 'textarea' }))).toBe(false);
    expect(shouldFocusSearchOnSlash(target({ tagName: 'SELECT' }))).toBe(false);
    expect(shouldFocusSearchOnSlash(target({ tagName: 'DIV', isContentEditable: true }))).toBe(
      false,
    );
    expect(
      shouldFocusSearchOnSlash(
        target({
          tagName: 'SPAN',
          closest: () => ({}),
        }),
      ),
    ).toBe(false);
  });

  it('allows normal page targets', () => {
    expect(shouldFocusSearchOnSlash(null)).toBe(true);
    expect(shouldFocusSearchOnSlash(target({ tagName: 'BUTTON', isContentEditable: false }))).toBe(
      true,
    );
    expect(shouldFocusSearchOnSlash(target({ tagName: 'BODY', isContentEditable: false }))).toBe(
      true,
    );
  });
});

describe('groupSuggestions', () => {
  it('puts owned titles first, deduplicates, and filters adult items when locked', () => {
    const grouped = groupSuggestions(
      'me',
      [
        { title: 'Metropolis', year: 1927 },
        { title: 'Midnight Express Adult', year: 1999, isAdult: true },
      ],
      [
        { title: 'metropolis', source: 'library', year: 1927 },
        { title: 'Megalopolis', source: 'library', year: 2024 },
        { title: 'Memory XXX Scene', source: 'history' },
        { title: 'Memento', source: 'history' },
      ],
      false,
    );

    expect(grouped.owned.map((i) => i.title)).toEqual(['Metropolis', 'Megalopolis']);
    expect(grouped.other.map((i) => i.title)).toEqual(['Memento']);
  });

  it('includes adult suggestions when vault is unlocked', () => {
    const grouped = groupSuggestions(
      'me',
      [{ title: 'Memory Adult Cut', year: 1999, isAdult: true }],
      [{ title: 'Memory XXX Scene', source: 'history' }],
      true,
    );

    expect(grouped.owned.map((i) => i.title)).toEqual(['Memory Adult Cut']);
    expect(grouped.other.map((i) => i.title)).toEqual(['Memory XXX Scene']);
  });

  it('returns empty groups for queries shorter than 2 chars', () => {
    expect(groupSuggestions('m', [{ title: 'Metropolis' }], [], false)).toEqual({
      owned: [],
      other: [],
    });
  });
});

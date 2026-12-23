import { describe, expect, it } from 'vitest';
import { resolveMissingSearchTarget } from './libraryTile';

describe('resolveMissingSearchTarget', () => {
  it('routes missing movies and shows to the right search category', () => {
    expect(resolveMissingSearchTarget({ id: 1, title: 'Dune', type: 'movie' }, 'radarr:1')).toEqual({
      query: 'Dune',
      category: 'movies',
    });
    expect(resolveMissingSearchTarget({ id: 2, title: 'Severance', type: 'show' }, 'sonarr:2')).toEqual({
      query: 'Severance',
      category: 'tv',
    });
    expect(resolveMissingSearchTarget({ id: 3, title: 'Andor', type: 'series' }, '3')).toEqual({
      query: 'Andor',
      category: 'tv',
    });
  });

  it('returns null for adult titles or blank titles so they never leak into GET URLs', () => {
    expect(resolveMissingSearchTarget({ id: 9, title: 'Private Title', type: 'adult' }, 'whisparr:9')).toBeNull();
    expect(resolveMissingSearchTarget({ id: 10, title: 'Private Title' }, 'whisparr:10')).toBeNull();
    expect(resolveMissingSearchTarget({ id: 11, title: 'Private Title', type: 'xxx' }, '11')).toBeNull();
    expect(resolveMissingSearchTarget({ id: 12, title: '   ', type: 'movie' }, 'radarr:12')).toBeNull();
  });
});

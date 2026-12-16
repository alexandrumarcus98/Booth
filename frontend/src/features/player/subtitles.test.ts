import { describe, expect, it } from 'vitest';
import type { SubtitleTrack } from '@/types/api';
import {
  buildShiftedVtt,
  onlineSubtitleLabel,
  onlineSubtitleQuery,
  pickSubtitleTrack,
  subtitleOptionLabel,
} from './subtitles';

function track(partial: Partial<SubtitleTrack>): SubtitleTrack {
  return {
    id: 'e2',
    label: 'English · built-in',
    language: 'en',
    source: 'embedded',
    sdh: false,
    forced: false,
    status: 'ready',
    progress: null,
    url: '/api/stream/subtitles/t/e2.vtt',
    ...partial,
  };
}

describe('buildShiftedVtt', () => {
  it('shifts cues with and without an hours part', () => {
    const vtt = 'WEBVTT\n\n00:01.000 --> 00:02.500\nHi\n\n01:00:03.000 --> 01:00:04.000 line:90%\nBye\n';
    const out = buildShiftedVtt(vtt, 1.5);
    expect(out).toContain('00:00:02.500 --> 00:00:04.000\nHi');
    expect(out).toContain('01:00:04.500 --> 01:00:05.500 line:90%');
  });

  it('adds a header and converts SRT commas', () => {
    const out = buildShiftedVtt('1\r\n00:00:01,000 --> 00:00:02,000\r\nHi\r\n', -0.5);
    expect(out.startsWith('WEBVTT\n\n')).toBe(true);
    expect(out).toContain('00:00:00.500 --> 00:00:01.500');
  });
});

describe('pickSubtitleTrack', () => {
  it('prefers full subtitles over SDH and never picks forced or failed tracks', () => {
    const tracks = [
      track({ id: 'e3', sdh: true }),
      track({ id: 'e4', forced: true }),
      track({ id: 'e2' }),
      track({ id: 'f0', language: 'ro', source: 'file' }),
    ];
    expect(pickSubtitleTrack(tracks, 'en')?.id).toBe('e2');
    expect(pickSubtitleTrack(tracks, 'ro')?.id).toBe('f0');
    expect(pickSubtitleTrack([track({ status: 'failed' })], 'en')).toBeUndefined();
    expect(pickSubtitleTrack(tracks, 'de')).toBeUndefined();
  });
});

describe('subtitleOptionLabel', () => {
  it('shows extraction progress', () => {
    expect(subtitleOptionLabel(track({ status: 'extracting', progress: 41.9 }))).toBe('English · built-in (42% ready)');
    expect(subtitleOptionLabel(track({}))).toBe('English · built-in');
  });
});

describe('onlineSubtitleQuery', () => {
  it('turns a series release name into show, season and episode', () => {
    expect(onlineSubtitleQuery('Severance.S02E03.1080p.WEB-DL')).toEqual({ q: 'Severance', season: 2, episode: 3 });
  });

  it('keeps year for movies and drops quality tags', () => {
    expect(onlineSubtitleQuery('Dune.Part.Two.2024.2160p.UHD.BluRay.REMUX')).toEqual({ q: 'Dune Part Two', year: 2024 });
  });

  it('treats a leading year-shaped number as part of the title, using the release year after it', () => {
    expect(onlineSubtitleQuery('1917.2019.1080p.BluRay')).toEqual({ q: '1917', year: 2019 });
    expect(onlineSubtitleQuery('Blade.Runner.2049.2017.1080p')).toEqual({ q: 'Blade Runner 2049', year: 2017 });
    expect(onlineSubtitleQuery('1917.1080p.BluRay')).toEqual({ q: '1917' });
  });

  it('returns null for empty or tag-only names', () => {
    expect(onlineSubtitleQuery('')).toBeNull();
    expect(onlineSubtitleQuery('2160p.WEB-DL')).toBeNull();
  });
});

describe('onlineSubtitleLabel', () => {
  it('labels language, flags and popularity', () => {
    expect(
      onlineSubtitleLabel({
        file_id: 1,
        language: 'en',
        release: 'Rel',
        downloads: 1200,
        hearing_impaired: true,
        ai_translated: true,
        fps: null,
        url: '/api/subtitles/file/1.vtt',
      }),
    ).toBe('EN · Rel · SDH · AI-translated · 1.2k downloads');
  });
});

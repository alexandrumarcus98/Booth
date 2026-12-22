/** Subtitle helpers for the theater player: offset shifting, track choice, remembered language. */

import type { OnlineSubtitleHit, SubtitleTrack } from '@/types/api';

function parseTimestampSeconds(ts: string): number {
  const clean = ts.trim().replace(',', '.');
  const parts = clean.split(':');
  if (parts.length === 3) {
    return Number(parts[0]) * 3600 + Number(parts[1]) * 60 + Number(parts[2]);
  }
  if (parts.length === 2) {
    return Number(parts[0]) * 60 + Number(parts[1]);
  }
  return Number(clean) || 0;
}

function formatVttTimestamp(seconds: number): string {
  const clamped = Math.max(0, seconds);
  const hrs = Math.floor(clamped / 3600);
  const mins = Math.floor((clamped % 3600) / 60);
  const secs = Math.floor(clamped % 60);
  const ms = Math.round((clamped - Math.floor(clamped)) * 1000);
  const pad2 = (n: number) => String(n).padStart(2, '0');
  const pad3 = (n: number) => String(n).padStart(3, '0');
  return `${pad2(hrs)}:${pad2(mins)}:${pad2(secs)}.${pad3(ms)}`;
}

export function buildShiftedVtt(rawText: string, offsetSeconds: number): string {
  const normalized = rawText.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
  const lines = normalized.split('\n');
  const out: string[] = [];
  const hasHeader = lines[0]?.trim().startsWith('WEBVTT');
  if (!hasHeader) {
    out.push('WEBVTT', '');
  }

  // Hours are optional in WebVTT (ffmpeg writes `mm:ss.mmm` for the first hour).
  const timeRangeRe = /^((?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3})\s+-->\s+((?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3})(.*)$/;
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    const match = line.match(timeRangeRe);
    if (match) {
      const start = parseTimestampSeconds(match[1]) + offsetSeconds;
      const end = parseTimestampSeconds(match[2]) + offsetSeconds;
      out.push(`${formatVttTimestamp(start)} --> ${formatVttTimestamp(Math.max(start, end))}${match[3] || ''}`);
    } else {
      out.push(line);
    }
  }
  return out.join('\n');
}

const SUBTITLE_PREF_KEY = 'muuvies.subtitleLanguage';

// The remembered subtitle language is a per-viewer convenience: storage can be
// unavailable (private window, blocked site data) and the player must not care.
export function readSubtitlePref(): string | null {
  try {
    return window.localStorage.getItem(SUBTITLE_PREF_KEY);
  } catch {
    return null;
  }
}

export function writeSubtitlePref(value: string): void {
  try {
    window.localStorage.setItem(SUBTITLE_PREF_KEY, value);
  } catch {
    /* ignore */
  }
}

/** Best track for a remembered language: full subtitles before SDH, never forced-only tracks. */
export function pickSubtitleTrack(tracks: SubtitleTrack[], language: string): SubtitleTrack | undefined {
  const usable = tracks.filter((t) => t.language === language && t.status !== 'failed' && !t.forced);
  return usable.find((t) => !t.sdh) ?? usable[0];
}

export function subtitleOptionLabel(track: SubtitleTrack): string {
  if (track.status === 'extracting') return `${track.label} (${Math.round(track.progress ?? 0)}% ready)`;
  if (track.status === 'queued') return `${track.label} (preparing)`;
  if (track.status === 'failed') return `${track.label} (unavailable)`;
  return track.label;
}

const SERIES_TOKEN = /\bS(\d{1,2})(?:E(\d{1,3}))?\b/i;
const YEAR_TOKEN = /\b(19\d{2}|20\d{2})\b/;
const TECH_TOKEN =
  /\b(?:2160p|1080p|720p|480p|4k|uhd|bluray|blu-ray|remux|web-?dl|webrip|hdtv|x26[45]|h\.?26[45]|hevc|hdr10?\+?|dv|atmos|truehd|dts|aac|eac3|multi|complete)\b/i;

/** Search terms for an online subtitle lookup, taken from the playing title; null when nothing usable. */
export function onlineSubtitleQuery(
  title: string,
): { q: string; season?: number; episode?: number; year?: number } | null {
  const text = (title || '').replace(/[._]+/g, ' ').replace(/\s+/g, ' ').trim();
  if (!text) return null;
  const clean = (s: string) => s.replace(/[\s\-–([]+$/, '').trim();

  const series = SERIES_TOKEN.exec(text);
  if (series) {
    const q = clean(text.slice(0, series.index));
    if (!q) return null;
    const out: { q: string; season?: number; episode?: number } = { q, season: Number(series[1]) };
    if (series[2]) out.episode = Number(series[2]);
    return out;
  }
  // The release year is the last year-shaped token before the first tech token. Earlier ones can belong to the
  // title itself ("1917 2019", "Blade Runner 2049 2017"), so a lone leading number is a title, not a year.
  const techAt = TECH_TOKEN.exec(text)?.index ?? text.length;
  const head = text.slice(0, techAt);
  const years = [...head.matchAll(new RegExp(YEAR_TOKEN.source, 'g'))];
  const last = years[years.length - 1];
  if (last && last.index !== undefined && last.index > 0) {
    const q = clean(text.slice(0, last.index));
    if (q) return { q, year: Number(last[1]) };
  }
  const tech = TECH_TOKEN.exec(text);
  const q = clean(tech ? text.slice(0, tech.index) : text);
  return q ? { q } : null;
}

export function onlineSubtitleLabel(hit: OnlineSubtitleHit): string {
  const parts = [hit.language.toUpperCase(), hit.release || 'Unnamed release'];
  if (hit.hearing_impaired) parts.push('SDH');
  if (hit.ai_translated) parts.push('AI-translated');
  if (hit.downloads > 0) {
    parts.push(hit.downloads >= 1000 ? `${(hit.downloads / 1000).toFixed(1)}k downloads` : `${hit.downloads} downloads`);
  }
  return parts.join(' · ');
}

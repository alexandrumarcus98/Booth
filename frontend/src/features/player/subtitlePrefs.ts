export const SUBTITLE_LANGS: ReadonlyArray<readonly [string, string]> = [
  ['en', 'English'],
  ['ro', 'Romanian'],
  ['es', 'Spanish'],
  ['fr', 'French'],
  ['de', 'German'],
  ['it', 'Italian'],
  ['pt-br', 'Portuguese (BR)'],
];

export const DEFAULT_SUBTITLE_LANG = 'en';
export const SUBTITLE_LANG_STORAGE_KEY = 'muuvies_subtitle_lang';

const ALLOWED_LANGS = new Set(SUBTITLE_LANGS.map(([code]) => code));

export function getPreferredSubtitleLang(): string {
  try {
    if (typeof window === 'undefined') return DEFAULT_SUBTITLE_LANG;
    const saved = window.localStorage.getItem(SUBTITLE_LANG_STORAGE_KEY)?.trim().toLowerCase() ?? '';
    return ALLOWED_LANGS.has(saved) ? saved : DEFAULT_SUBTITLE_LANG;
  } catch {
    return DEFAULT_SUBTITLE_LANG;
  }
}

export function setPreferredSubtitleLang(lang: string): void {
  const normalized = lang.trim().toLowerCase();
  if (!ALLOWED_LANGS.has(normalized)) return;
  try {
    if (typeof window !== 'undefined') {
      window.localStorage.setItem(SUBTITLE_LANG_STORAGE_KEY, normalized);
    }
  } catch {
    // Ignore storage errors (private mode / quota).
  }
}

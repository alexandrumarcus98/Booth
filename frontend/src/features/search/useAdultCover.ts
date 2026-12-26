import { useEffect, useState } from 'react';
import type { PreviewResponse } from '@/types/api';

// Keyed by stable item ID (`qb:<hash>` / `whisparr:<id>`) rather than the
// rotating Fernet preview token so refreshes reuse already-resolved cover URLs.
const coverCache = new Map<string, string | null>();

export function clearAdultCoverCache(): void {
  coverCache.clear();
}

/**
 * Lazily resolves one Vault-gated cover image URL (`/api/vault/x/preview/img/<token>`)
 * for an adult library item that carries a `preview_token`. Never fires when locked.
 */
export function useAdultCover(
  cacheKey: string,
  previewToken: string | null | undefined,
  vaultUnlocked: boolean,
): string | null {
  const [url, setUrl] = useState<string | null>(() => {
    if (!vaultUnlocked || !cacheKey) return null;
    return coverCache.get(cacheKey) ?? null;
  });

  useEffect(() => {
    if (!vaultUnlocked) {
      clearAdultCoverCache();
      setUrl(null);
      return;
    }
    if (coverCache.has(cacheKey)) {
      setUrl(coverCache.get(cacheKey) ?? null);
      return;
    }
    if (!previewToken) {
      setUrl(null);
      return;
    }

    const ctrl = new AbortController();
    fetch(`/api/vault/x/preview/${encodeURIComponent(previewToken)}`, {
      credentials: 'same-origin',
      signal: ctrl.signal,
    })
      .then(async (res) => {
        if (!res.ok) return null;
        const data = (await res.json()) as PreviewResponse;
        const firstId = data?.images?.[0]?.id;
        return firstId ? `/api/vault/x/preview/img/${encodeURIComponent(firstId)}` : null;
      })
      .then((resolved) => {
        if (ctrl.signal.aborted) return;
        coverCache.set(cacheKey, resolved);
        setUrl(resolved);
      })
      .catch(() => {
        if (!ctrl.signal.aborted) {
          coverCache.set(cacheKey, null);
          setUrl(null);
        }
      });

    return () => ctrl.abort();
  }, [cacheKey, previewToken, vaultUnlocked]);

  return vaultUnlocked ? url : null;
}

import { useEffect, useState } from 'react';
import type { PreviewResponse } from '@/types/api';

const coverCache = new Map<string, string | null>();

export function clearAdultCoverCache(): void {
  coverCache.clear();
}

/**
 * Lazily resolves one Vault-gated cover image URL (`/api/vault/x/preview/img/<token>`)
 * for an adult library item that carries a `preview_token`. Never fires when locked.
 */
export function useAdultCover(
  previewToken: string | null | undefined,
  vaultUnlocked: boolean,
): string | null {
  const [url, setUrl] = useState<string | null>(() => {
    if (!vaultUnlocked || !previewToken) return null;
    return coverCache.get(previewToken) ?? null;
  });

  useEffect(() => {
    if (!vaultUnlocked) {
      clearAdultCoverCache();
      setUrl(null);
      return;
    }
    if (!previewToken) {
      setUrl(null);
      return;
    }
    if (coverCache.has(previewToken)) {
      setUrl(coverCache.get(previewToken) ?? null);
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
        coverCache.set(previewToken, resolved);
        setUrl(resolved);
      })
      .catch(() => {
        if (!ctrl.signal.aborted) {
          coverCache.set(previewToken, null);
          setUrl(null);
        }
      });

    return () => ctrl.abort();
  }, [previewToken, vaultUnlocked]);

  return vaultUnlocked ? url : null;
}

import { useEffect, useState, type CSSProperties } from 'react';
import { useAdultCover } from '@/features/search/useAdultCover';

export interface ArtworkProps {
  title: string;
  cacheKey: string;
  posterUrl?: string | null;
  backdropUrl?: string | null;
  previewToken?: string | null;
  colour?: string | null;
  isAdult?: boolean;
  vaultUnlocked?: boolean;
  variant?: 'poster' | 'wide' | 'card';
  preferWide?: boolean;
  alt?: string;
  className?: string;
}

/**
 * Tinted artwork frame for House lights.
 * Non-vault images render greyscale multiplied with `--title-colour`.
 * Vault covers keep their natural colours (never tinted) and use `useAdultCover` when unlocked.
 */
export function Artwork({
  title,
  cacheKey,
  posterUrl,
  backdropUrl,
  previewToken,
  colour,
  isAdult = false,
  vaultUnlocked = false,
  variant = 'poster',
  preferWide = false,
  alt = '',
  className = '',
}: ArtworkProps) {
  const candidate = preferWide ? backdropUrl || posterUrl : posterUrl || backdropUrl;
  const [failedUrl, setFailedUrl] = useState<string | null>(null);

  useEffect(() => {
    setFailedUrl(null);
  }, [candidate]);

  const directUrl =
    isAdult && !vaultUnlocked ? null : candidate && candidate !== failedUrl ? candidate : null;

  const adultCover = useAdultCover(
    cacheKey,
    isAdult && vaultUnlocked && !directUrl ? previewToken : null,
    vaultUnlocked,
  );

  const src = isAdult ? (vaultUnlocked ? directUrl || adultCover : null) : directUrl;
  const style =
    !isAdult && colour ? ({ '--title-colour': colour } as CSSProperties) : undefined;
  const initial = title.trim().slice(0, 1).toUpperCase() || '·';

  return (
    <div
      className={`hl-art hl-art--${variant}${isAdult ? ' hl-art--vault' : ''}${className ? ` ${className}` : ''}`}
      style={style}
    >
      {src ? (
        <img
          src={src}
          alt={alt}
          className="hl-art-img"
          referrerPolicy="no-referrer"
          loading="lazy"
          onError={() => {
            if (candidate && src === candidate) setFailedUrl(candidate);
          }}
        />
      ) : (
        <span className="hl-art-fallback" aria-hidden="true">
          {initial}
        </span>
      )}
    </div>
  );
}

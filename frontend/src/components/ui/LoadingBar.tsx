import { useEffect, useRef, useState } from 'react';

type BarPhase = 'idle' | 'loading' | 'finishing';

/**
 * 2px accent bar pinned to the top of the viewport while something the user
 * asked for is loading (a search, the maintenance report). It eases towards
 * 85% while busy, then completes and fades using CSS transitions only so the
 * signed-in workspace doesn't load GSAP. Not used for background polling.
 */
export function LoadingBar({ active }: { active: boolean }) {
  const [phase, setPhase] = useState<BarPhase>(active ? 'loading' : 'idle');
  const prevActive = useRef(active);

  useEffect(() => {
    const wasActive = prevActive.current;
    prevActive.current = active;
    if (active) {
      setPhase('loading');
      return;
    }
    if (!wasActive) return;
    setPhase('finishing');
    const timer = window.setTimeout(() => setPhase('idle'), 450);
    return () => window.clearTimeout(timer);
  }, [active]);

  const cls =
    phase === 'loading'
      ? 'bp-loading-bar is-loading'
      : phase === 'finishing'
        ? 'bp-loading-bar is-finishing'
        : 'bp-loading-bar';

  return <div className={cls} aria-hidden="true" />;
}

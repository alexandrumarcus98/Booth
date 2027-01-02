import { useCallback, useEffect, useRef } from 'react';
import { prefersReducedMotion } from '@/motion/reducedMotion';

/**
 * Backdrop dismissal that only fires when the press both started and ended on
 * the backdrop. A plain `onClick` + `target === currentTarget` check also fires
 * when you press inside the panel (e.g. selecting text in an input) and release
 * outside it, which closed modals mid-typing.
 */
export function useBackdropDismiss(onDismiss: () => void) {
  const pressedOnBackdrop = useRef(false);
  const onPointerDown = useCallback((e: React.PointerEvent) => {
    pressedOnBackdrop.current = e.target === e.currentTarget;
  }, []);
  const onClick = useCallback(
    (e: React.MouseEvent) => {
      const startedHere = pressedOnBackdrop.current;
      pressedOnBackdrop.current = false;
      if (startedHere && e.target === e.currentTarget) onDismiss();
    },
    [onDismiss],
  );
  return { onPointerDown, onClick };
}

/** Fade the backdrop and lift the panel in when `active` turns true. */
const OPEN_MODAL_LAYER_SELECTOR =
  '[role="dialog"][data-state="open"], [role="alertdialog"][data-state="open"], [role="menu"][data-state="open"]';

/** Clear stale Radix `pointer-events: none` / scroll-lock left on <body> after closing layers. */
export function releaseStuckBodyPointerEvents(): void {
  if (typeof document === 'undefined') return;
  if (document.querySelector(OPEN_MODAL_LAYER_SELECTOR)) return;
  if (document.body.style.pointerEvents === 'none') {
    document.body.style.pointerEvents = '';
  }
  if (document.body.hasAttribute('data-scroll-locked')) {
    document.body.removeAttribute('data-scroll-locked');
  }
}

export function useDialogEnter(
  backdrop: React.RefObject<HTMLElement | null>,
  panel: React.RefObject<HTMLElement | null>,
  active: boolean,
) {
  useEffect(() => {
    if (!active || !backdrop.current) return;
    backdrop.current.style.visibility = '';
    backdrop.current.style.pointerEvents = '';
    if (panel.current) {
      panel.current.style.visibility = '';
      panel.current.style.pointerEvents = '';
    }
    if (prefersReducedMotion()) return;
    backdrop.current.classList.remove('is-dialog-exiting');
    backdrop.current.classList.add('is-dialog-entering');
    panel.current?.classList.remove('is-dialog-exiting');
    panel.current?.classList.add('is-dialog-entering');
  }, [active, backdrop, panel]);
}

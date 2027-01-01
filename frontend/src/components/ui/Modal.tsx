import { ReactNode, useCallback, useEffect, useRef, useState } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import { gsap, useGSAP, prefersReducedMotion } from '@/motion/gsap';
import { releaseStuckBodyPointerEvents, useDialogEnter } from './modalHooks';

interface ModalProps {
  open: boolean;
  onClose: () => void;
  label: string;
  /** Extra classes for the panel, e.g. `bp-modal-wide`. */
  panelClassName?: string;
  children: ReactNode;
}

const EXIT_FALLBACK_MS = 320;

/**
 * Shared dialog backed by Radix UI Dialog: animated in and out with GSAP,
 * closes on Escape or backdrop click, locks page scroll, and manages focus
 * restoration. Releases pointer-events immediately when closing so interrupted
 * exit tweens or nested menus can never leave the page unclickable.
 */
export function Modal({ open, onClose, label, panelClassName = '', children }: ModalProps) {
  const [mounted, setMounted] = useState(open);
  const backdrop = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const close = useCallback(() => onCloseRef.current(), []);

  if (open && !mounted) setMounted(true);

  useDialogEnter(backdrop, panel, open && mounted);

  // Exit animation, then unmount (with a fallback timer in case GSAP is interrupted).
  useGSAP(
    () => {
      if (open || !mounted) return;
      if (!backdrop.current || prefersReducedMotion()) {
        setMounted(false);
        return;
      }
      gsap.killTweensOf([backdrop.current, panel.current]);
      backdrop.current.style.pointerEvents = 'none';
      if (panel.current) panel.current.style.pointerEvents = 'none';
      gsap.to(panel.current, { autoAlpha: 0, y: 14, duration: 0.18, ease: 'power2.in' });
      gsap.to(backdrop.current, {
        autoAlpha: 0,
        duration: 0.22,
        delay: 0.04,
        ease: 'power2.in',
        onComplete: () => setMounted(false),
      });
    },
    { dependencies: [open, mounted] },
  );

  // Never let an interrupted exit animation leave a mounted invisible overlay behind.
  useEffect(() => {
    if (open || !mounted) return;
    const timer = window.setTimeout(() => {
      setMounted(false);
    }, EXIT_FALLBACK_MS);
    return () => window.clearTimeout(timer);
  }, [open, mounted]);

  // Clear any stale Radix body pointer-events lock after closing or unmounting.
  useEffect(() => {
    if (open) return;
    const rafId = requestAnimationFrame(() => releaseStuckBodyPointerEvents());
    return () => cancelAnimationFrame(rafId);
  }, [open, mounted]);

  useEffect(() => {
    return () => {
      requestAnimationFrame(() => releaseStuckBodyPointerEvents());
    };
  }, []);

  return (
    <Dialog.Root
      open={open}
      modal={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) close();
      }}
    >
      {mounted ? (
        <Dialog.Portal forceMount>
          <Dialog.Overlay
            forceMount
            ref={backdrop}
            className="bp-modal-backdrop"
            style={open ? undefined : { pointerEvents: 'none' }}
            aria-hidden={!open || undefined}
          >
            <Dialog.Content
              forceMount
              ref={panel}
              aria-describedby={undefined}
              aria-hidden={!open || undefined}
              className={`bp-modal ${panelClassName}`.trim()}
              style={open ? undefined : { pointerEvents: 'none' }}
              onOpenAutoFocus={(e) => {
                const firstField = panel.current?.querySelector<HTMLElement>(
                  'input:not([type="hidden"]), select, textarea',
                );
                if (firstField) {
                  e.preventDefault();
                  firstField.focus({ preventScroll: true });
                }
              }}
              onCloseAutoFocus={() => {
                requestAnimationFrame(() => releaseStuckBodyPointerEvents());
              }}
            >
              <Dialog.Title className="sr-only">{label}</Dialog.Title>
              {children}
            </Dialog.Content>
          </Dialog.Overlay>
        </Dialog.Portal>
      ) : null}
    </Dialog.Root>
  );
}

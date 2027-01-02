import { ReactNode, useCallback, useEffect, useRef, useState } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import { prefersReducedMotion } from '@/motion/reducedMotion';
import { releaseStuckBodyPointerEvents, useDialogEnter } from './modalHooks';

interface ModalProps {
  open: boolean;
  onClose: () => void;
  label: string;
  /** Extra classes for the panel, e.g. `bp-modal-wide`. */
  panelClassName?: string;
  children: ReactNode;
}

const EXIT_DURATION_MS = 220;

/**
 * Shared dialog backed by Radix UI Dialog: animated in and out with pure CSS
 * (keeping GSAP out of the signed-in workspace bundle), closes on Escape or
 * backdrop click, locks page scroll, and manages focus restoration. Releases
 * pointer-events immediately when closing so nested menus can never leave the
 * page unclickable.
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

  // Unmount cleanly after CSS exit animation.
  useEffect(() => {
    if (open || !mounted) return;
    if (prefersReducedMotion()) {
      setMounted(false);
      return;
    }
    const timer = window.setTimeout(() => {
      setMounted(false);
    }, EXIT_DURATION_MS);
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

  const stateClass = open ? 'is-dialog-entering' : 'is-dialog-exiting';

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
            className={`bp-modal-backdrop ${stateClass}`}
            style={open ? undefined : { pointerEvents: 'none' }}
            aria-hidden={!open || undefined}
          >
            <Dialog.Content
              forceMount
              ref={panel}
              aria-describedby={undefined}
              aria-hidden={!open || undefined}
              className={`bp-modal ${stateClass} ${panelClassName}`.trim()}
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

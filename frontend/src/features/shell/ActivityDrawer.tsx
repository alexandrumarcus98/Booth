import { useEffect, useMemo, useRef, useState } from 'react';
import { BellIcon, CloseIcon, MoonIcon, SegmentedTabs, SunIcon } from '@/components/ui';
import {
  type ActivityEvent,
  type ActivityFilter,
  buildActivityExportJson,
} from './activity';

export type { ActivityFilter } from './activity';

export interface ActivityDrawerProps {
  open: boolean;
  onClose: () => void;
  events: ActivityEvent[];
  unreadCount: number;
  loading: boolean;
  error: string | null;
  theme: 'light' | 'dark';
  onToggleTheme: () => void;
  hideThemeToggle?: boolean;
  lastSeenMs: number;
  onMarkAllRead: () => void;
}

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export default function ActivityDrawer({
  open,
  onClose,
  events,
  unreadCount,
  loading,
  error,
  theme,
  onToggleTheme,
  hideThemeToggle = false,
  lastSeenMs,
  onMarkAllRead,
}: ActivityDrawerProps) {
  const panelRef = useRef<HTMLDivElement>(null);
  const closeBtnRef = useRef<HTMLButtonElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  const [filter, setFilter] = useState<ActivityFilter>('all');

  // Body scroll lock, focus save/restore, Escape & Tab focus trap.
  useEffect(() => {
    if (!open) return;
    previousFocusRef.current = document.activeElement as HTMLElement | null;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    const rafId = requestAnimationFrame(() => {
      closeBtnRef.current?.focus();
    });

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onCloseRef.current();
        return;
      }
      if (e.key !== 'Tab' || !panelRef.current) return;
      const nodes = Array.from(
        panelRef.current.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
      ).filter((el) => el.offsetParent !== null);
      if (nodes.length === 0) return;
      const first = nodes[0];
      const last = nodes[nodes.length - 1];
      if (e.shiftKey) {
        if (document.activeElement === first || !panelRef.current.contains(document.activeElement)) {
          e.preventDefault();
          last.focus();
        }
      } else if (
        document.activeElement === last ||
        !panelRef.current.contains(document.activeElement)
      ) {
        e.preventDefault();
        first.focus();
      }
    };

    document.addEventListener('keydown', onKeyDown);
    return () => {
      cancelAnimationFrame(rafId);
      document.removeEventListener('keydown', onKeyDown);
      document.body.style.overflow = prevOverflow;
      previousFocusRef.current?.focus?.();
    };
  }, [open]);

  const filteredEvents = useMemo(() => {
    if (filter === 'all') return events;
    return events.filter((ev) => ev.kind === filter);
  }, [events, filter]);

  const handleExport = () => {
    const payload = buildActivityExportJson(filteredEvents);
    const blob = new Blob([payload], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `muuvies-activity-${new Date().toISOString().slice(0, 10)}.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  };

  if (!open) return null;

  return (
    <div
      className="ws-drawer-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={panelRef}
        className="ws-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="ws-activity-title"
      >
        <div className="ws-drawer-head">
          <div className="ws-drawer-title-wrap">
            <span className="ws-drawer-icon" aria-hidden="true">
              <BellIcon />
            </span>
            <h2 id="ws-activity-title" className="ws-drawer-title">
              Activity &amp; Audit Log
            </h2>
            {unreadCount > 0 && (
              <span className="ws-drawer-badge">{unreadCount} new</span>
            )}
          </div>
          <div className="ws-drawer-head-actions">
            {!hideThemeToggle && (
              <button
                type="button"
                className="bp-icon-btn"
                onClick={onToggleTheme}
                aria-label={`Switch to ${theme === 'light' ? 'dark' : 'light'} theme`}
                title={`Switch to ${theme === 'light' ? 'dark' : 'light'} theme`}
              >
                {theme === 'light' ? <MoonIcon /> : <SunIcon />}
              </button>
            )}
            <button
              ref={closeBtnRef}
              type="button"
              className="bp-icon-btn"
              onClick={onClose}
              aria-label="Close activity log"
              title="Close"
            >
              <CloseIcon />
            </button>
          </div>
        </div>

        <SegmentedTabs
          value={filter}
          onValueChange={setFilter}
          items={[
            { value: 'all', label: 'All' },
            { value: 'snatches', label: 'Snatches' },
            { value: 'transfers', label: 'Transfers' },
            { value: 'system', label: 'System' },
          ]}
          ariaLabel="Filter activity"
          listClassName="ws-drawer-filters"
          tabClassName="ws-drawer-filter"
        />

        <div className="ws-drawer-feed">
          {error && (
            <p className="bp-alert ws-drawer-error" role="alert">
              {error}
            </p>
          )}
          {loading && filteredEvents.length === 0 ? (
            <p className="ws-drawer-empty">Loading activity…</p>
          ) : filteredEvents.length === 0 && !error ? (
            <p className="ws-drawer-empty">No recent events in this view.</p>
          ) : (
            filteredEvents.map((ev) => {
              const isUnread = ev.timestampMs > lastSeenMs;
              return (
                <div
                  key={ev.id}
                  className={`ws-drawer-event${isUnread ? ' is-unread' : ''}`}
                >
                  <span
                    className={`ws-drawer-avatar${ev.accent ? ' is-accent' : ''}`}
                    aria-hidden="true"
                  >
                    {ev.initials}
                  </span>
                  <div className="ws-drawer-event-body">
                    <p className="ws-drawer-event-line">
                      <strong>{ev.actor}</strong> {ev.action}
                    </p>
                    <p className="ws-drawer-event-detail">{ev.detail}</p>
                    <p className="ws-drawer-event-meta">{ev.meta}</p>
                  </div>
                  {isUnread && <span className="ws-drawer-dot" aria-label="Unread" />}
                </div>
              );
            })
          )}
        </div>

        <div className="ws-drawer-footer">
          <button
            type="button"
            className="ws-drawer-mark"
            onClick={onMarkAllRead}
            disabled={unreadCount === 0}
          >
            Mark all read
          </button>
          <button
            type="button"
            className="bp-pill bp-pill-ghost"
            onClick={handleExport}
            disabled={filteredEvents.length === 0}
          >
            Export Log
          </button>
        </div>
      </div>
    </div>
  );
}

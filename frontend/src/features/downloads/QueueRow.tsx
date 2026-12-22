import { AlertIcon, InfoTooltip, PlayIcon, RowActionMenu } from '@/components/ui';
import {
  detectQueueResolution,
  formatQueueState,
  isQueueItemPaused,
  type QueueAction,
  type QueueTorrentDisplayItem,
  type StoryboardState,
} from './queue';
import { StoryboardPanel } from './Storyboard';

interface QueueRowProps {
  item: QueueTorrentDisplayItem;
  isBusy: boolean;
  previewOpen: boolean;
  board?: StoryboardState;
  activeSliceIdx: number;
  hoveredSliceIdx: number | null;
  previewPaused: boolean;
  onTogglePreview: (item: QueueTorrentDisplayItem) => void;
  onWatch: (item: QueueTorrentDisplayItem) => void;
  onAction: (hash: string, action: QueueAction) => void;
  onRequestDelete: (hash: string) => void;
  onTogglePaused: () => void;
  onHoverSlice: (idx: number | null) => void;
  onSelectSlice: (idx: number) => void;
}

export function QueueRow({
  item,
  isBusy,
  previewOpen,
  board,
  activeSliceIdx,
  hoveredSliceIdx,
  previewPaused,
  onTogglePreview,
  onWatch,
  onAction,
  onRequestDelete,
  onTogglePaused,
  onHoverSlice,
  onSelectSlice,
}: QueueRowProps) {
  const dlSpeed = item.download_speed_formatted || '0 B/s';
  const ulSpeed = item.upload_speed_formatted || '0 B/s';
  const progressPct = Math.max(0, Math.min(100, Number(item.progress || 0)));
  const isPaused = isQueueItemPaused(item.state);
  const stateDisplay = formatQueueState(item.state, progressPct);
  const stateClass =
    stateDisplay.tone === 'active'
      ? ' is-active'
      : stateDisplay.tone === 'done'
        ? ' is-done'
        : stateDisplay.tone === 'error'
          ? ' is-error'
          : '';
  const resInfo = detectQueueResolution(item.name);

  return (
    <article className="ws-dl-row">
      <div className="ws-dl-row-top">
        <div className="ws-dl-row-main">
          <h3 className="ws-dl-row-title">{item.name}</h3>
          <p className="ws-dl-row-sub">
            {[resInfo.label, item.category].filter(Boolean).join(' · ')}
            {item.streaming && progressPct < 100 ? ' · Streaming' : ''}
          </p>
          {item.file_warning ? (
            <p className="ws-dl-row-warn" role="note">
              <AlertIcon className="ws-dl-row-warn-icon" />
              <span>
                <span className="sr-only">Unsafe files: </span>
                {item.file_warning}
              </span>
            </p>
          ) : null}
        </div>

        <span className="ws-dl-cell ws-dl-status" data-label="Status">
          <span
            className={`ws-dl-state${stateClass}`}
            title={item.state && item.state !== stateDisplay.label ? item.state : undefined}
          >
            {stateDisplay.label}
          </span>
        </span>

        <div className="ws-dl-cell ws-dl-prog" data-label="Progress" aria-label={`Progress ${progressPct.toFixed(1)}%`}>
          <div className="ws-dl-progress">
            <div
              className="ws-dl-progress-fill"
              style={{
                width: `${progressPct}%`,
                background:
                  stateDisplay.tone === 'error'
                    ? 'var(--bp-accent)'
                    : progressPct >= 100
                      ? 'var(--bp-tertiary)'
                      : isPaused
                        ? 'var(--bp-muted)'
                        : 'var(--bp-primary)',
              }}
            />
          </div>
          <span className="bp-meta">{progressPct.toFixed(0)}%</span>
        </div>

        <span className="ws-dl-cell bp-meta ws-dl-size" data-label="Size">
          {item.size_formatted || '—'}
        </span>

        <span className="ws-dl-cell bp-meta ws-dl-eta" data-label="ETA">
          {progressPct >= 100 ? `UL ${ulSpeed}` : `${item.eta_formatted || '∞'} · ${dlSpeed}`}
        </span>

        <div className="ws-dl-row-right">
          <InfoTooltip
            content={
              progressPct >= 100
                ? 'Play'
                : 'Play the downloaded part; it downloads in order from now on'
            }
          >
            <button
              type="button"
              className="bp-pill bp-pill-ghost"
              disabled={isBusy}
              onClick={() => onWatch(item)}
            >
              <PlayIcon />
              <span>{progressPct >= 100 ? 'Watch' : 'Watch now'}</span>
            </button>
          </InfoTooltip>
          <RowActionMenu
            label={`More actions for ${item.name}`}
            items={[
              {
                label: previewOpen ? 'Hide 5s preview' : 'Preview 5s',
                disabled: isBusy || progressPct <= 0,
                onSelect: () => onTogglePreview(item),
              },
              {
                label: isPaused ? 'Resume' : 'Pause',
                disabled: isBusy,
                onSelect: () => onAction(item.hash, isPaused ? 'resume' : 'pause'),
              },
              {
                label: 'Delete',
                disabled: isBusy,
                danger: true,
                onSelect: () => onRequestDelete(item.hash),
              },
            ]}
          />
        </div>
      </div>

      {previewOpen && board ? (
        <StoryboardPanel
          item={item}
          board={board}
          activeSliceIdx={activeSliceIdx}
          hoveredSliceIdx={hoveredSliceIdx}
          previewPaused={previewPaused}
          onTogglePaused={onTogglePaused}
          onClose={() => onTogglePreview(item)}
          onWatch={() => onWatch(item)}
          onHoverSlice={onHoverSlice}
          onSelectSlice={onSelectSlice}
        />
      ) : null}

    </article>
  );
}

import { CloseIcon, Modal } from '@/components/ui';
import type { QueueTorrentItem } from '@/types/api';

interface DeleteConfirmModalProps {
  item: QueueTorrentItem | null;
  deleteFiles: boolean;
  busy: boolean;
  error: string | null;
  onChangeDeleteFiles: (value: boolean) => void;
  onClose: () => void;
  onConfirm: () => void;
}

export function DeleteConfirmModal({
  item,
  deleteFiles,
  busy,
  error,
  onChangeDeleteFiles,
  onClose,
  onConfirm,
}: DeleteConfirmModalProps) {
  return (
    <Modal
      open={Boolean(item)}
      onClose={onClose}
      label="Confirm torrent deletion"
    >
      {item && (
        <div className="ws-detail-modal">
          <div className="ws-detail-head">
            <div style={{ minWidth: 0 }}>
              <h2 className="ws-detail-title">Remove transfer from queue?</h2>
              <p className="ws-detail-raw">
                {item.size_formatted ? `${item.size_formatted} · ` : ''}
                {item.state}
              </p>
            </div>
            <button
              type="button"
              className="bp-icon-btn"
              aria-label="Close confirmation"
              onClick={onClose}
            >
              <CloseIcon />
            </button>
          </div>

          <div className="ws-confirm-box">{item.name}</div>

          {error ? (
            <div className="bp-alert" role="alert">
              {error}
            </div>
          ) : null}

          <label className="ws-confirm-check">
            <input
              type="checkbox"
              checked={deleteFiles}
              onChange={(e) => onChangeDeleteFiles(e.target.checked)}
            />
            <span>Also delete downloaded files from disk</span>
          </label>

          <div className="ws-detail-footer">
            <div className="ws-detail-footer-actions">
              <button
                type="button"
                className="bp-pill bp-pill-ghost"
                disabled={busy}
                onClick={onClose}
              >
                Cancel
              </button>
              <button
                type="button"
                className="bp-pill bp-pill-danger"
                disabled={busy}
                onClick={onConfirm}
              >
                {busy
                  ? 'Removing…'
                  : deleteFiles
                    ? 'Delete with files'
                    : 'Remove torrent'}
              </button>
            </div>
          </div>
        </div>
      )}
    </Modal>
  );
}

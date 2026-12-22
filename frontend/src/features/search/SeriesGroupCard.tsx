import { Fragment, useState, type ReactNode } from 'react';
import type { SearchResultItem } from '@/types/api';
import { seasonLabel, type SeriesGroupView } from './seriesGroups';

interface SeriesGroupCardProps {
  group: SeriesGroupView;
  defaultOpen?: boolean;
  renderRow: (item: SearchResultItem) => ReactNode;
}

/** One show: header with best resolution and release count; opens into seasons (packs first, then episodes). */
export function SeriesGroupCard({ group, defaultOpen = false, renderRow }: SeriesGroupCardProps) {
  const [open, setOpen] = useState(defaultOpen);
  const panelId = `series-${group.showKey.replace(/[^a-z0-9]+/g, '-')}`;
  return (
    <section className="bp-series" aria-label={group.title}>
      <button
        type="button"
        className="bp-series-head"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((v) => !v)}
      >
        <span className="bp-series-title">{group.title}</span>
        <span className="bp-series-meta">
          {group.bestResolution && <span className="bp-badge bp-meta">{group.bestResolution}</span>}
          <span className="bp-meta">
            {group.total} {group.total === 1 ? 'release' : 'releases'}
          </span>
          <span className="bp-series-chevron" aria-hidden="true">
            {open ? '−' : '+'}
          </span>
        </span>
      </button>
      {open && (
        <div id={panelId} className="bp-series-body">
          {group.seasons.map((s) => (
            <div key={s.season} className="bp-series-season">
              <h3 className="bp-series-season-title">{seasonLabel(s.season, s.packs.length, s.episodes.length)}</h3>
              <div className="ws-result-table" role="list">
                <div className="ws-result-headrow" aria-hidden="true">
                  <span>Release</span>
                  <span className="ws-num">Size</span>
                  <span className="ws-num">Seeds</span>
                  <span className="ws-num ws-hide-sm">Score</span>
                  <span />
                </div>
                {[...s.packs, ...s.episodes].map((item) => (
                  <Fragment key={item.guid}>{renderRow(item)}</Fragment>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

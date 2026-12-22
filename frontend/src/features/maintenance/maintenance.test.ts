import { describe, expect, it } from 'vitest';
import { groupArrWarnings, type ArrWarning } from './maintenance';

describe('groupArrWarnings', () => {
  it('groups repeated warnings by service and normalized message while preserving order', () => {
    const warnings: ArrWarning[] = [
      {
        service: 'whisparr',
        queue_id: 1,
        title: 'Scene A',
        message: 'Series title mismatch; automatic import is not possible',
      },
      {
        service: 'sonarr',
        queue_id: 2,
        title: 'Show B',
        message: 'No files found are eligible for import',
      },
      {
        service: 'whisparr',
        queue_id: 3,
        title: 'Scene C',
        message: '  series title mismatch;   automatic import is not possible ',
      },
    ];

    const groups = groupArrWarnings(warnings);
    expect(groups).toHaveLength(2);
    expect(groups[0].service).toBe('whisparr');
    expect(groups[0].items.map((i) => i.queue_id)).toEqual([1, 3]);
    expect(groups[1].service).toBe('sonarr');
    expect(groups[1].items.map((i) => i.queue_id)).toEqual([2]);
  });

  it('uses a fallback message when missing', () => {
    const groups = groupArrWarnings([{ service: 'radarr', title: 'Movie A' }]);
    expect(groups).toHaveLength(1);
    expect(groups[0].message).toBe('Warning');
  });
});

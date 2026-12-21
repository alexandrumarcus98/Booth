import type { MaintenanceReport } from '@/types/api';

export type ArrWarning = NonNullable<MaintenanceReport['arr_warnings']>[number];

export interface ArrWarningGroup {
  key: string;
  service: string;
  message: string;
  items: ArrWarning[];
}

export function groupArrWarnings(warnings: ArrWarning[]): ArrWarningGroup[] {
  const groups = new Map<string, ArrWarningGroup>();
  for (const w of warnings) {
    const service = (w.service || 'arr').trim();
    const message = (w.message || '').trim().replace(/\s+/g, ' ');
    const key = `${service.toLowerCase()}::${message.toLowerCase()}`;
    const existing = groups.get(key);
    if (existing) {
      existing.items.push(w);
    } else {
      groups.set(key, {
        key,
        service,
        message: message || 'Warning',
        items: [w],
      });
    }
  }
  return Array.from(groups.values());
}

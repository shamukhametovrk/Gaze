import 'fake-indexeddb/auto';
import { expect, it } from 'vitest';
import type { EventRecord } from './queue';

it('migrates the old queue without changing legacy IDs or losing records', async () => {
  const legacy: EventRecord = {
    interval_id: 'legacy-id', collector_id: 'collector', source: 'browser_extension',
    target_type: 'website', measurement_basis: 'active_tab_in_focused_window',
    target_id: 'example.com', started_at: '2026-01-01T00:00:00Z',
    ended_at: '2026-01-01T00:00:30Z', end_reason: 'periodic_flush'
  };
  await new Promise<void>((resolve, reject) => {
    const request = indexedDB.open('gaze-activity-queue', 1);
    request.onupgradeneeded = () => {
      const store = request.result.createObjectStore('events', { keyPath: 'seq', autoIncrement: true });
      store.createIndex('id', 'event.interval_id', { unique: true });
      store.add({ owner: 'a', event: legacy });
      request.result.createObjectStore('meta', { keyPath: 'key' });
    };
    request.onerror = () => reject(request.error);
    request.onsuccess = () => { request.result.close(); resolve(); };
  });
  const queue = await import('./queue');
  expect(await queue.pending('a', 10)).toEqual([legacy]);
  await queue.add('a', legacy);
  await queue.add('a', { ...legacy, revision: 1 });
  expect(await queue.pending('a', 10)).toEqual([legacy, { ...legacy, revision: 1 }]);
  await queue.settle('a', [legacy.interval_id]);
  expect(await queue.pending('a', 10)).toEqual([{ ...legacy, revision: 1 }]);
});

import 'fake-indexeddb/auto';
import { beforeEach, describe, expect, it } from 'vitest';
import { add, clear, counts, eventKey, MAX_RECORDS, pending, settle, type EventRecord } from './queue';

const event = (id: number): EventRecord => ({ interval_id: String(id), collector_id: 'collector',
  source: 'browser_extension', target_type: 'website', measurement_basis: 'active_tab_in_focused_window',
  target_id: 'example.com', started_at: '2026-01-01T00:00:00Z', ended_at: '2026-01-01T00:00:30Z', end_reason: 'periodic_flush' });
beforeEach(async () => { await clear(); });

describe('persistent queue', () => {
  it('keeps distinct revisions and settles only the requested version', async () => {
    const first = { ...event(1), revision: 1 };
    const second = { ...event(1), revision: 2, end_reason: 'focus_lost' };
    await add('a', first); await add('a', second); await add('a', first);
    expect(await pending('a', 10)).toEqual([first, second]);
    await settle('a', [eventKey(first)]);
    expect(await pending('a', 10)).toEqual([second]);
  });
  it('orders by insertion and isolates owners during delivery and settlement', async () => {
    await add('server-a', event(1)); await add('server-b', event(2)); await add('server-a', event(3));
    expect((await pending('server-a', 10)).map(x => x.interval_id)).toEqual(['1', '3']);
    await settle('server-b', ['1', '2']);
    expect(await counts()).toEqual({ pending: 2, rejected: 0, lost: 0 });
    await add('server-a', { ...event(1), target_id: 'changed.example' });
    expect((await pending('server-a', 1))[0].target_id).toBe('example.com');
  });
  it('counts each rejected record once and removes its payload', async () => {
    await add('a', event(1)); await add('a', event(2));
    await settle('a', ['1', '1'], 'bad_time'); await settle('a', ['1'], 'bad_time');
    await settle('a', ['2'], 'Message containing example.com');
    expect(await counts()).toEqual({ pending: 0, rejected: 2, lost: 2 });
    await clear(); expect(await counts()).toEqual({ pending: 0, rejected: 0, lost: 0 });
  });
  it('evicts the oldest record at capacity', async () => {
    for (let i = 0; i <= MAX_RECORDS; i++) await add('a', event(i));
    expect((await pending('a', 1))[0].interval_id).toBe('1');
    expect(await counts()).toEqual({ pending: MAX_RECORDS, rejected: 0, lost: 1 });
  }, 30000);
});

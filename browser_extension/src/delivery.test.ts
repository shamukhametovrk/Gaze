import 'fake-indexeddb/auto';
import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';
import { deliver, owner } from './delivery';
import { add, clear, counts, pending, type EventRecord } from './queue';
import type { Settings } from './settings';

const settings: Settings = { serverUrl: 'https://gaze.example', collectorId: 'collector', token: 'token',
  collectorName: '', namePrompt: false, consent: true, paused: false, language: 'ru' };
const record = (id: string): EventRecord => ({ interval_id: id, collector_id: settings.collectorId,
  source: 'browser_extension', target_type: 'website', measurement_basis: 'active_tab_in_focused_window',
  target_id: 'example.com', started_at: '2026-01-01T00:00:00Z', ended_at: '2026-01-01T00:00:30Z', end_reason: 'periodic_flush' });
const response = (status: number, body?: unknown) => new Response(body === undefined ? null : JSON.stringify(body), { status });
const signal = () => new AbortController().signal;
beforeEach(async () => { await clear(); });
afterEach(() => { vi.unstubAllGlobals(); });

describe('delivery', () => {
  it('retains revisions while the server lacks support and sends them after support returns', async () => {
    const revised = { ...record('1'), revision: 1 };
    await add(owner(settings), revised);
    await add(owner(settings), record('2'));
    const fetch = vi.fn().mockResolvedValue(response(204));
    vi.stubGlobal('fetch', fetch);
    await deliver(settings, signal());
    expect(JSON.parse(fetch.mock.calls[0][1].body).events).toEqual([record('2')]);
    expect(await pending(owner(settings), 10)).toEqual([revised]);
    await deliver({ ...settings, revisionServer: settings.serverUrl }, signal());
    expect(await pending(owner(settings), 10)).toEqual([]);
  });
  it('retains the original events after 503 and retries them', async () => {
    await add(owner(settings), record('1'));
    const fetch = vi.fn().mockResolvedValueOnce(response(503)).mockResolvedValueOnce(response(204));
    vi.stubGlobal('fetch', fetch);
    expect(await deliver(settings, signal())).toBe('retry');
    expect(await pending(owner(settings), 10)).toEqual([record('1')]);
    expect(await deliver(settings, signal())).toBe('accepted');
    expect(fetch.mock.calls[0][1].body).toBe(fetch.mock.calls[1][1].body);
    expect((await counts()).pending).toBe(0);
  });
  it('removes only indexed rejections and sends remaining records', async () => {
    for (const id of ['1', '2', '3']) await add(owner(settings), record(id));
    const fetch = vi.fn().mockResolvedValueOnce(response(400, { code: 'invalid_event', event_errors: [{ index: 1 }] }))
      .mockResolvedValueOnce(response(204));
    vi.stubGlobal('fetch', fetch);
    expect(await deliver(settings, signal())).toBe('accepted');
    expect(JSON.parse(fetch.mock.calls[1][1].body).events.map((e: EventRecord) => e.interval_id)).toEqual(['1', '3']);
    expect(await counts()).toEqual({ pending: 0, rejected: 1, lost: 1 });
  });
  it('splits unindexed failures and preserves good events', async () => {
    for (const id of ['1', '2', '3']) await add(owner(settings), record(id));
    vi.stubGlobal('fetch', vi.fn(async (_url: string, options: RequestInit) => {
      const events = JSON.parse(options.body as string).events as EventRecord[];
      return events.some(e => e.interval_id === '2') ? response(400, { code: 'invalid_event' }) : response(204);
    }));
    expect(await deliver(settings, signal())).toBe('accepted');
    expect(await counts()).toEqual({ pending: 0, rejected: 1, lost: 1 });
  });
  it('preserves queue on revoked session and cancellation', async () => {
    await add(owner(settings), record('1'));
    const fetch = vi.fn().mockResolvedValueOnce(response(401, { code: 'session_invalid' }));
    vi.stubGlobal('fetch', fetch);
    expect(await deliver(settings, signal())).toBe('revoked');
    const controller = new AbortController(); controller.abort();
    expect(await deliver(settings, controller.signal)).toBe('retry');
    expect(fetch).toHaveBeenCalledTimes(1);
    expect((await counts()).pending).toBe(1);
  });
});

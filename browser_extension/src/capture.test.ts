import { beforeEach, describe, expect, it, vi } from 'vitest';
import { TabCapture, websiteHost, type CapturedInterval } from './capture';

function event() { return { addListener: vi.fn() }; }
let state: Record<string, unknown>;
let local: Record<string, unknown>;
let focused: boolean;
let url: string;
let permission: boolean;
let idle: string;
beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-01-01T00:00:00Z'));
  state = {}; local = {}; focused = true; url = 'https://Sub.Example.com/private?q=secret#fragment'; permission = true; idle = 'active';
  vi.stubGlobal('chrome', {
    storage: { local: {
      get: async (key: string) => ({ [key]: local[key] }),
      set: async (value: Record<string, unknown>) => Object.assign(local, structuredClone(value)),
      remove: async (key: string) => { delete local[key]; },
    }, session: {
      get: async (key: string) => ({ [key]: state[key] }),
      set: async (value: Record<string, unknown>) => Object.assign(state, structuredClone(value)),
      remove: async (key: string) => { delete state[key]; },
    } },
    permissions: { contains: async () => permission, onAdded: event(), onRemoved: event() },
    idle: { queryState: async () => idle, onStateChanged: event() },
    windows: { getAll: async () => [{ id: 1, focused }], onFocusChanged: event(), onRemoved: event() },
    tabs: { query: async () => [{ id: 2, url }], onActivated: event(), onUpdated: event(), onRemoved: event() },
  });
});

describe('tab capture', () => {
  it('keeps one ID across flushes and finalizes at the same endpoint after restart', async () => {
    const events: CapturedInterval[] = [];
    const emit = (item: CapturedInterval) => { events.push(item); };
    const capture = new TabCapture(emit, () => {});
    await capture.refresh(true, true);
    vi.advanceTimersByTime(30_000);
    await capture.tick();
    const restored = new TabCapture(emit, () => {});
    await restored.refresh(true, true);
    await restored.stop();
    expect(events).toHaveLength(2);
    expect(events[0]).toMatchObject({ revision: 1, end_reason: 'periodic_flush' });
    expect(events[1]).toMatchObject({ interval_id: events[0].interval_id, revision: 2,
      ended_at: events[0].ended_at, end_reason: 'collector_stopped' });
    expect(events[0].interval_id).toBeTruthy();
  });
  it('starts a new interval at local midnight', async () => {
    vi.setSystemTime(new Date(2026, 0, 1, 23, 59, 45));
    const events: CapturedInterval[] = [];
    const capture = new TabCapture(item => { events.push(item); }, () => {});
    await capture.refresh(true, true);
    vi.advanceTimersByTime(30_000);
    await capture.tick();
    await capture.stop();
    expect(events.map(e => e.end_reason)).toEqual(['day_boundary', 'periodic_flush', 'collector_stopped']);
    expect(events[0].ended_at).toBe(events[1].started_at);
    expect(events[0].interval_id).not.toBe(events[1].interval_id);
    expect(events[1].interval_id).toBe(events[2].interval_id);
  });
  it('finalizes the last observed revision after a browser restart', async () => {
    const events: CapturedInterval[] = [];
    const emit = (item: CapturedInterval) => { events.push(item); };
    const capture = new TabCapture(emit, () => {});
    await capture.refresh(true, true);
    vi.advanceTimersByTime(30_000);
    await capture.tick();
    state = {}; // Session storage is cleared when the browser exits.
    vi.advanceTimersByTime(300_000);
    const restored = new TabCapture(emit, () => {});
    await restored.refresh(true, true);
    expect(events[1]).toMatchObject({ interval_id: events[0].interval_id, revision: 2,
      ended_at: events[0].ended_at, end_reason: 'browser_closed' });
    expect(restored.active).toBe(true);
  });
  it('retains only the hostname of web pages', () => {
    expect(websiteHost('https://Sub.Example.com/a?b=c#d')).toBe('sub.example.com');
    for (const value of ['chrome://settings', 'file:///secret', 'invalid', 'about:blank']) expect(websiteHost(value)).toBeNull();
  });
  it('flushes continuous activity and stops on focus loss', async () => {
    const events: CapturedInterval[] = [];
    const capture = new TabCapture(item => { events.push(item); }, () => {});
    capture.start();
    await capture.refresh(true);
    expect(capture.active).toBe(true);
    vi.advanceTimersByTime(30_000);
    await capture.tick();
    expect(events[0]).toMatchObject({ target_id: 'sub.example.com', end_reason: 'periodic_flush' });
    vi.advanceTimersByTime(5_000); focused = false;
    await capture.tick();
    expect(capture.active).toBe(false);
    expect(events[1].end_reason).toBe('focus_lost');
    expect(JSON.stringify(events)).not.toContain('secret');
  });
  it('stops without permission and resumes only when enabled and unlocked', async () => {
    const events: CapturedInterval[] = [];
    const capture = new TabCapture(item => { events.push(item); }, () => {});
    await capture.refresh(true);
    vi.advanceTimersByTime(1000); permission = false;
    await capture.tick();
    expect(events[0].end_reason).toBe('permission_revoked');
    permission = true; idle = 'locked'; await capture.tick();
    expect(capture.active).toBe(false);
    idle = 'active'; await capture.refresh(false); await capture.tick();
    expect(capture.active).toBe(false);
    await capture.refresh(true); expect(capture.active).toBe(true);
  });
  it('does not count a long sleep or a new browser session as activity', async () => {
    const events: CapturedInterval[] = [];
    const capture = new TabCapture(item => { events.push(item); }, () => {});
    await capture.refresh(true); vi.advanceTimersByTime(30_000);
    await capture.tick();
    vi.advanceTimersByTime(300_000);
    const restored = new TabCapture(item => { events.push(item); }, () => {});
    await restored.refresh(true);
    expect(events).toHaveLength(1);
    expect(restored.active).toBe(true);
    state = {};
    const restarted = new TabCapture(item => { events.push(item); }, () => {});
    await restarted.refresh(true);
    expect(events).toHaveLength(1);
  });
});

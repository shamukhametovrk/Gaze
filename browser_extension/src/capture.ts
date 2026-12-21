export type CapturedInterval = {
  interval_id?: string;
  revision?: number;
  target_id: string;
  started_at: string;
  ended_at: string;
  end_reason: string;
};

type Segment = { host: string; tabId: number; windowId: number; start: number; observed: number;
  intervalId?: string; revision?: number; pending?: { end: number; reason: string; final: boolean } };
const KEY = 'gazeCaptureSegment';
const BACKUP = 'gazeCaptureRevisionBackup';
const MAX = 60_000;

export function websiteHost(url?: string): string | null {
  try {
    const parsed = new URL(url ?? '');
    if (!['http:', 'https:'].includes(parsed.protocol)) return null;
    const host = parsed.hostname.toLowerCase();
    return host && host.length <= 255 ? host : null;
  } catch { return null; }
}

export class TabCapture {
  private segment: Segment | null = null;
  private enabled = false;
  private initialized = false;
  private registered = false;
  private revisions = false;
  constructor(
    private emit: (interval: CapturedInterval) => Promise<void> | void,
    private enqueue: (task: () => Promise<void>) => void,
  ) {}
  get active(): boolean { return this.segment !== null; }

  start(): void {
    if (this.registered) return;
    this.registered = true;
    const schedule = (reason: string) => this.enqueue(() => this.reconcile(reason));
    chrome.tabs.onActivated.addListener(() => schedule('target_changed'));
    chrome.tabs.onUpdated.addListener((_id, change) => {
      if (change.url !== undefined || change.status === 'complete') schedule('target_changed');
    });
    chrome.tabs.onRemoved.addListener(id => {
      const at = Date.now();
      this.enqueue(async () => {
        if (this.segment?.tabId === id) await this.finish('target_closed', at);
        await this.reconcile('target_changed');
      });
    });
    chrome.windows.onFocusChanged.addListener(id => {
      const at = Date.now();
      this.enqueue(async () => {
        if (this.segment && this.segment.windowId !== id) await this.finish('focus_lost', at);
        await this.reconcile('focus_lost');
      });
    });
    chrome.windows.onRemoved.addListener(id => {
      const at = Date.now();
      this.enqueue(async () => {
        if (this.segment?.windowId === id) await this.finish('browser_closed', at);
        await this.reconcile('focus_lost');
      });
    });
    chrome.idle.onStateChanged.addListener(state => {
      const at = Date.now();
      this.enqueue(async () => {
        if (state === 'locked') await this.finish('device_locked', at);
        else await this.reconcile('focus_lost');
      });
    });
    chrome.permissions.onRemoved.addListener(permissions => {
      const at = Date.now();
      this.enqueue(async () => {
        if (permissions.permissions?.includes('tabs')) await this.finish('permission_revoked', at);
        await this.reconcile('permission_revoked');
      });
    });
    chrome.permissions.onAdded.addListener(() => schedule('permission_revoked'));
  }

  async refresh(enabled: boolean, revisions = false): Promise<void> {
    this.enabled = enabled;
    this.revisions = revisions;
    if (!this.initialized) {
      this.initialized = true;
      const saved = (await chrome.storage.session.get(KEY))[KEY] as Segment | undefined;
      const backup = (await chrome.storage.local.get(BACKUP))[BACKUP] as Segment | undefined;
      if (saved && typeof saved.host === 'string' && Number.isFinite(saved.start) && Number.isFinite(saved.observed)) {
        this.segment = saved.intervalId && backup?.intervalId ? backup : saved;
      } else {
        if (backup?.intervalId && Number.isFinite(backup.start) && Number.isFinite(backup.observed)) {
          this.segment = backup;
          await this.resumePending();
          if (this.segment) await this.finish('browser_closed', this.segment.observed);
        }
      }
    }
    await this.resumePending();
    await this.reconcile(enabled ? 'focus_lost' : 'collector_stopped');
  }

  async tick(): Promise<void> { await this.reconcile('focus_lost', true); }

  async stop(): Promise<void> {
    this.enabled = false;
    await this.finish('collector_stopped');
  }

  private async persist(): Promise<void> {
    if (this.segment?.intervalId) await chrome.storage.local.set({ [BACKUP]: this.segment });
    else await chrome.storage.local.remove(BACKUP);
    if (this.segment) await chrome.storage.session.set({ [KEY]: this.segment });
    else await chrome.storage.session.remove(KEY);
  }

  private async resumePending(): Promise<void> {
    const s = this.segment;
    if (!s?.pending) return;
    const { end, reason, final } = s.pending;
    await this.emit({ ...(s.intervalId ? { interval_id: s.intervalId, revision: s.revision } : {}),
      target_id: s.host, started_at: new Date(s.start).toISOString(),
      ended_at: new Date(end).toISOString(), end_reason: reason });
    if (final) this.segment = null;
    else if (s.intervalId) { s.revision = (s.revision ?? 1) + 1; delete s.pending; }
    await this.persist();
  }

  private async checkpoint(end: number, reason: string, final: boolean): Promise<void> {
    const s = this.segment;
    if (!s || end <= s.start) {
      if (final) { this.segment = null; await this.persist(); }
      return;
    }
    s.pending = { end, reason, final };
    await this.persist();
    await this.resumePending();
  }

  private async finish(reason: string, end = Date.now()): Promise<void> {
    await this.resumePending();
    const s = this.segment;
    if (!s) return;
    // A long gap may include sleep or browser inactivity. Only retain observed time.
    if (end - s.observed > MAX) end = s.observed;
    end = Math.max(s.start, end);
    if (s.intervalId) {
      await this.splitDays(end);
      await this.checkpoint(end, reason, true);
      return;
    }
    let cursor = s.start;
    while (cursor < end) {
      const boundary = Math.min(end, cursor + MAX);
      await this.emit({ target_id: s.host, started_at: new Date(cursor).toISOString(),
        ended_at: new Date(boundary).toISOString(), end_reason: boundary < end ? 'periodic_flush' : reason });
      cursor = boundary;
    }
    this.segment = null;
    await this.persist();
  }

  private async splitDays(end: number): Promise<void> {
    while (this.segment?.intervalId) {
      const s = this.segment;
      const midnight = new Date(s.start);
      midnight.setHours(24, 0, 0, 0);
      const boundary = midnight.getTime();
      if (boundary > end) break;
      const target = { host: s.host, tabId: s.tabId, windowId: s.windowId };
      await this.checkpoint(boundary, 'day_boundary', true);
      this.segment = this.newSegment(target, boundary);
      await this.persist();
    }
  }

  private newSegment(target: { host: string; tabId: number; windowId: number }, now: number): Segment {
    return { ...target, start: now, observed: now,
      ...(this.revisions ? { intervalId: crypto.randomUUID(), revision: 1 } : {}) };
  }

  private async reconcile(reason: string, flush = false): Promise<void> {
    const now = Date.now();
    let target: { host: string; tabId: number; windowId: number } | null = null;
    let endReason = reason;
    if (!this.enabled) endReason = 'collector_stopped';
    else if (!await chrome.permissions.contains({ permissions: ['tabs'] })) endReason = 'permission_revoked';
    else {
      const idle = await chrome.idle.queryState(60);
      if (idle === 'locked') endReason = 'device_locked';
      else {
        const windows = await chrome.windows.getAll({ populate: false });
        const focused = windows.find(w => w.focused && w.id !== undefined);
        if (focused?.id !== undefined) {
          const tabs = await chrome.tabs.query({ active: true, windowId: focused.id });
          const tab = tabs[0];
          const host = websiteHost(tab?.url);
          if (host && tab?.id !== undefined) target = { host, tabId: tab.id, windowId: focused.id };
        } else endReason = 'focus_lost';
      }
    }
    const s = this.segment;
    const same = s && target && s.host === target.host && s.tabId === target.tabId && s.windowId === target.windowId;
    if (s && (now - s.observed > MAX || !same)) await this.finish(endReason, now);
    if (same && this.segment && flush) {
      if (this.segment.intervalId) {
        await this.splitDays(now);
        await this.checkpoint(now, 'periodic_flush', false);
      } else if (now - this.segment.start >= 30_000) await this.finish('periodic_flush', now);
    }
    if (target && !this.segment) this.segment = this.newSegment(target, now);
    else if (this.segment) this.segment.observed = now;
    await this.persist();
  }
}

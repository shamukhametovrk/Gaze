import type { CapturedInterval } from './capture';

export type EventRecord = CapturedInterval & {
  revision?: number;
  interval_id: string;
  collector_id: string;
  source: 'browser_extension';
  target_type: 'website';
  measurement_basis: 'active_tab_in_focused_window';
};

// Small, bounded records leave room for IndexedDB keys and storage overhead.
export const MAX_RECORDS = 1024;
const JOURNAL_LIMIT = 128;
const DB_NAME = 'gaze-activity-queue';
type Row = { seq?: number; owner: string; event: EventRecord };
export function eventKey(event: Pick<EventRecord, 'interval_id' | 'revision'>): string {
  return event.revision === undefined ? event.interval_id : `${event.interval_id}:${event.revision}`;
}
type Rejection = { interval_id: string; rejected_at: string; reason: string };
type Meta = { key: 'stats'; rejected: number; lost: number; journal: Rejection[] };
const initial = (): Meta => ({ key: 'stats', rejected: 0, lost: 0, journal: [] });
let database: Promise<IDBDatabase> | undefined;

function db(): Promise<IDBDatabase> {
  if (!database) database = new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, 2);
    request.onupgradeneeded = () => {
      if (request.transaction && request.transaction.db.objectStoreNames.contains('events')) {
        const store = request.transaction.objectStore('events');
        store.deleteIndex('id');
        store.createIndex('id', 'eventKey', { unique: true });
        const cursor = store.openCursor();
        cursor.onsuccess = () => {
          const item = cursor.result;
          if (!item) return;
          const row = item.value;
          row.eventKey = eventKey(row.event);
          item.update(row);
          item.continue();
        };
        return;
      }
      const store = request.result.createObjectStore('events', { keyPath: 'seq', autoIncrement: true });
      store.createIndex('id', 'eventKey', { unique: true });
      request.result.createObjectStore('meta', { keyPath: 'key' });
    };
    request.onsuccess = () => {
      const result = request.result;
      result.onversionchange = () => { result.close(); database = undefined; };
      resolve(result);
    };
    request.onerror = () => reject(request.error);
  });
  return database;
}
function result<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}
async function transaction<T>(mode: IDBTransactionMode, fn: (events: IDBObjectStore, meta: IDBObjectStore) => Promise<T>): Promise<T> {
  const tx = (await db()).transaction(['events', 'meta'], mode);
  const done = new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onabort = () => reject(tx.error ?? new Error('transaction_aborted'));
    tx.onerror = () => {}; // Abort is reported by onabort.
  });
  try {
    const value = await fn(tx.objectStore('events'), tx.objectStore('meta'));
    await done;
    return value;
  } catch (error) {
    try { tx.abort(); } catch { /* already completed */ }
    await done.catch(() => {});
    throw error;
  }
}
async function stats(store: IDBObjectStore): Promise<Meta> {
  return await result(store.get('stats')) as Meta | undefined ?? initial();
}
function bounded(event: EventRecord, owner: string): EventRecord {
  const fields = [event.interval_id, event.collector_id, event.target_id, event.started_at, event.ended_at, event.end_reason];
  if (fields.some(value => typeof value !== 'string' || value.length > 255) ||
      !owner || owner.length > 2100 || !event.interval_id ||
      (event.revision !== undefined && (!Number.isSafeInteger(event.revision) || event.revision < 1))) throw new Error('invalid_record');
  // Copy only contract fields, even if the caller supplied additional properties.
  return { ...(event.revision === undefined ? {} : { revision: event.revision }), interval_id: event.interval_id, collector_id: event.collector_id,
    source: 'browser_extension', target_type: 'website', measurement_basis: 'active_tab_in_focused_window',
    target_id: event.target_id, started_at: event.started_at, ended_at: event.ended_at, end_reason: event.end_reason };
}

export async function add(owner: string, event: EventRecord): Promise<void> {
  const record = bounded(event, owner);
  await transaction('readwrite', async (events, meta) => {
    const key = eventKey(record);
    if (await result(events.index('id').getKey(key)) !== undefined) return;
    const m = await stats(meta);
    const count = await result(events.count());
    if (count >= MAX_RECORDS) {
      const oldest = await result(events.openCursor());
      if (oldest) { await result(oldest.delete()); m.lost++; }
    }
    await result(events.add({ owner, event: record, eventKey: key }));
    await result(meta.put(m));
  });
}

export async function pending(owner: string, limit: number, allowRevisions = true): Promise<EventRecord[]> {
  if (limit <= 0) return [];
  return transaction('readonly', async events => {
    const rows = await result(events.getAll()) as Row[];
    return rows.filter(row => row.owner === owner && (allowRevisions || row.event.revision === undefined))
      .slice(0, Math.floor(limit)).map(row => row.event);
  });
}

export async function settle(owner: string, ids: string[], reason?: string): Promise<void> {
  await transaction('readwrite', async (events, meta) => {
    const m = await stats(meta);
    for (const id of new Set(ids)) {
      const row = await result(events.index('id').get(id)) as Row | undefined;
      if (!row || row.owner !== owner || row.seq === undefined) continue;
      await result(events.delete(row.seq));
      if (reason !== undefined) {
        // Server messages can contain submitted data. Keep only a short error code.
        const code = /^[a-z][a-z0-9_]{0,63}$/.test(reason) ? reason : 'invalid_event';
        m.rejected++; m.lost++;
        m.journal.push({ interval_id: id, rejected_at: new Date().toISOString(), reason: code });
      }
    }
    m.journal = m.journal.slice(-JOURNAL_LIMIT);
    await result(meta.put(m));
  });
}

export async function counts(): Promise<{ pending: number; rejected: number; lost: number }> {
  return transaction('readonly', async (events, meta) => {
    const [count, m] = await Promise.all([result(events.count()), stats(meta)]);
    return { pending: count, rejected: m.rejected, lost: m.lost };
  });
}
export async function clear(): Promise<void> {
  await transaction('readwrite', async (events, meta) => {
    await result(events.clear());
    await result(meta.clear());
  });
}

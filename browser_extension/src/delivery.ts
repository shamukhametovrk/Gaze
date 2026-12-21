import { pending, settle, eventKey, type EventRecord } from "./queue";
import type { Settings } from "./settings";

export function owner(s: Settings) {
  return JSON.stringify([s.serverUrl, s.collectorId]);
}

type Outcome = "accepted" | "retry" | "revoked";
type EventError = {index?: number; code?: string};

export async function deliver(s: Settings, signal: AbortSignal): Promise<Outcome> {
  const key = owner(s);
  async function send(events: EventRecord[]): Promise<Outcome> {
    if (!events.length) return "accepted";
    if (signal.aborted) return "retry";
    let response: Response;
    try {
      response = await fetch(s.serverUrl + "/api/activity-intervals/batch", {
        method: "POST", redirect: "error", credentials: "omit",
        headers: {Authorization: "Bearer " + s.token, "Content-Type": "application/json"},
        body: JSON.stringify({events}), signal: AbortSignal.any([signal, AbortSignal.timeout(10000)])
      });
    } catch { return "retry"; }
    if (signal.aborted) return "retry";
    if (response.status === 204) {
      await settle(key, events.map(eventKey));
      return "accepted";
    }
    const error = await response.json().catch(() => null);
    if (signal.aborted) return "retry";
    if (response.status === 401 && error?.code === "session_invalid") return "revoked";
    if (![400, 422].includes(response.status) ||
        !["invalid_event", "validation_error"].includes(error?.code)) return "retry";

    const errors: EventError[] = error.event_errors ?? [];
    if (!Array.isArray(errors)) return "retry";
    if (errors.length) {
      const bad = new Set<number>();
      for (const item of errors) {
        const index = item?.index;
        if (typeof index !== "number" || !Number.isInteger(index) || !events[index]) return "retry";
        bad.add(index);
      }
      await settle(key, Array.from(bad, i => eventKey(events[i])), error.code);
      return send(events.filter((_, i) => !bad.has(i)));
    }
    // A schema failure for the whole request does not prove a specific event is invalid.
    if (error.code !== "invalid_event") return "retry";
    if (events.length === 1) {
      await settle(key, [eventKey(events[0])], error.code);
      return "accepted";
    }
    const half = Math.floor(events.length / 2);
    const first = await send(events.slice(0, half));
    return first === "accepted" ? send(events.slice(half)) : first;
  }
  while (!signal.aborted) {
    const events = await pending(key, 500, Boolean(s.serverUrl && s.revisionServer === s.serverUrl));
    if (!events.length) return "accepted";
    const outcome = await send(events);
    if (outcome !== "accepted") return outcome;
  }
  return "retry";
}

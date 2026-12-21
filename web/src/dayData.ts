import type { Activity } from './api'

export type Segment = { a: number; b: number; item: Activity }
export type Group = Activity['target_type'] | 'device'
export type Range = { a: number; b: number }
export const minute = 60_000
export const hour = 60 * minute
export const colors = ['#ff829e', '#ac97ff', '#79d9ee', '#80dfbc', '#f8bf79', '#888ba6']
export const keyOf = (s: Segment, group: Group) =>
  group === 'device' ? s.item.collector_id : s.item.target_type === group ? s.item.target_id : null

// Input is clipped to the local day and sorted by start. Never count a
// transition between devices, or treat a pause as a change of activity.
export function summarize(items: Segment[], midnight: number, length: number) {
  const last = new Map<string, Segment>()
  const runs: Segment[] = []
  const hours = new Float64Array(Math.ceil(length / hour))
  let end = midnight, total = 0, changes = 0
  let longest = items[0]
  for (const s of items) {
    for (let a = Math.max(end, s.a); a < s.b;) {
      const i = Math.floor((a - midnight) / hour)
      const b = Math.min(s.b, midnight + (i + 1) * hour)
      hours[i] += b - a
      total += b - a
      a = b
    }
    end = Math.max(end, s.b)
    const prev = last.get(s.item.collector_id)
    let run: Segment
    const same = prev && prev.item.target_id === s.item.target_id && prev.item.target_type === s.item.target_type
    if (same && prev && prev.b >= s.a) {
      run = prev
      run.b = Math.max(run.b, s.b)
    } else {
      if (prev && prev.b === s.a) changes++
      run = { ...s }
      runs.push(run)
      last.set(s.item.collector_id, run)
    }
    if (run.b - run.a > longest.b - longest.a) longest = run
  }
  const peak = midnight + hours.indexOf(Math.max(...hours)) * hour
  return { runs, total, changes, longest, end, peak, peakTime: Math.max(...hours) }
}

export function ranking(items: Segment[], group: Group, range: Range) {
  const sums = new Map<string, { id:string; time:number; end:number }>()
  for (const s of items) {
    if (s.a >= range.b) break
    if (s.b <= range.a) continue
    const id = keyOf(s, group)
    if (id === null) continue
    const row = sums.get(id) ?? { id, time:0, end:range.a }
    const b = Math.min(s.b, range.b)
    row.time += Math.max(0, b - Math.max(row.end, s.a))
    row.end = Math.max(row.end, b)
    sums.set(id, row)
  }
  return [...sums.values()].sort((a,b) => b.time - a.time)
}

// Height represents the union of active times. Split that height in
// proportion to activity on concurrent devices, keeping the drawing bounded.
export function buckets(items: Segment[], range: Range, step: number, group: Group, palette: Map<string, number>) {
  const bars = Array.from({length:Math.ceil((range.b-range.a)/step)}, () => ({
    parts:new Float64Array(colors.length), active:0, sum:0, end:range.a,
  }))
  for (const s of items) {
    if (s.a >= range.b) break
    if (s.b <= range.a) continue
    const id = keyOf(s,group)
    const color = id === null ? colors.length-1 : palette.get(id) ?? colors.length-1
    const stop = Math.min(range.b, s.b)
    for (let a = Math.max(range.a, s.a); a < stop;) {
      const i = Math.floor((a-range.a)/step)
      const b = Math.min(stop, range.a + (i+1)*step)
      const bar = bars[i]
      bar.parts[color] += b-a
      bar.sum += b-a
      bar.active += Math.max(0,b-Math.max(a,bar.end))
      bar.end = Math.max(bar.end,b)
      a = b
    }
  }
  return bars
}

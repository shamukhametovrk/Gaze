import { describe, expect, it } from 'vitest'
import { buckets, hour, minute, ranking, summarize, type Segment } from './dayData'

function entry(from:number, to:number, app:string, device='pc'):Segment {
  return {a:from*minute,b:to*minute,item:{
    interval_id:device+from, collector_id:device, source:'windows_agent',
    target_type:'application', target_id:app, end_reason:'test',
    started_at:new Date(from*minute).toISOString(), ended_at:new Date(to*minute).toISOString(),
  }}
}

describe('day statistics',()=>{
  it('unions overlaps, joins adjacent runs and ignores switches after a break or across devices',()=>{
    const result=summarize([
      entry(25,50,'A'),entry(36,61,'C','phone'),entry(50,85,'A'),
      entry(85,120,'B'),entry(121,130,'A'),
    ],0,24*hour)
    expect(result.total).toBe(104*minute)
    expect(result.longest).toMatchObject({a:25*minute,b:85*minute})
    expect(result.changes).toBe(1)
    expect(result.peak).toBe(hour)
    expect(result.peakTime).toBe(hour)
  })
  it('clips ranks and bars at selection boundaries and groups other apps without double counting',()=>{
    const items=[entry(0,20,'A'),entry(6,11,'A','phone'),entry(11,14,'B','phone')]
    const range={a:5*minute,b:15*minute}
    expect(ranking(items,'application',range).map(r=>r.time)).toEqual([10*minute,3*minute])
    expect(ranking(items,'device',range).map(r=>r.time)).toEqual([10*minute,8*minute])
    const bars=buckets(items,range,5*minute,'application',new Map([['A',0]]))
    expect(bars.map(b=>b.active)).toEqual([5*minute,5*minute])
    expect(bars[1].parts[5]).toBe(3*minute)
  })
  it('includes the last hour of a 25-hour day and resolves tied hours to the first',()=>{
    const data=summarize([entry(0,60,'A'),entry(1440,1500,'B')],0,25*hour)
    expect(data.total).toBe(2*hour)
    expect(data.peak).toBe(0)
    expect(data.changes).toBe(0)
  })
})

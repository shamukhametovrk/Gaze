import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import Day from './Day'
import { Activity, api } from './api'

afterEach(()=>{cleanup();vi.restoreAllMocks()})

describe('day timeline',()=>{
  it('loads all 500-item pages and draws the overview without a DOM bar per interval',async()=>{
    vi.spyOn(api,'collectors').mockResolvedValue([])
    const now=new Date()
    const midnight=+new Date(now.getFullYear(),now.getMonth(),now.getDate())
    // Keep the entire fixture in the past even when the test runs near midnight.
    const end=midnight-1000
    const items:Activity[]=Array.from({length:1000},(_,i)=>({
      interval_id:String(i),collector_id:'device',source:'android',target_type:'application',
      target_id:'App 0',started_at:new Date(end-(1000-i)*3000).toISOString(),
      ended_at:new Date(end-(1000-i)*3000+2000).toISOString(),end_reason:'test'
    }))
    const history=vi.spyOn(api,'history').mockImplementation(async params=>{
      expect(params.get('limit')).toBe('500')
      return params.has('cursor')?{items:items.slice(500),next_cursor:null}:
        {items:items.slice(0,500),next_cursor:'next'}
    })
    const ctx={scale:vi.fn(),fillRect:vi.fn(),fillStyle:'',globalAlpha:1}
    vi.spyOn(HTMLCanvasElement.prototype,'getContext').mockReturnValue(ctx as unknown as CanvasRenderingContext2D)
    vi.spyOn(HTMLCanvasElement.prototype,'getBoundingClientRect').mockReturnValue({width:800} as DOMRect)
    const {container}=render(<Day en logout={()=>{}}/>)
    const input=screen.getByLabelText('Date')
    const yesterday=new Date(now.getFullYear(),now.getMonth(),now.getDate()-1)
    const date=[yesterday.getFullYear(),String(yesterday.getMonth()+1).padStart(2,'0'),String(yesterday.getDate()).padStart(2,'0')].join('-')
    fireEvent.change(input,{target:{value:date}})
    expect(screen.getByRole('status',{name:'Loading…'})).toBeInTheDocument()
    expect(container.querySelector('.daymetrics')).toBeNull()
    await screen.findByRole('heading',{name:'Time breakdown'})
    expect(screen.queryByRole('status',{name:'Loading…'})).toBeNull()
    expect(history.mock.calls.some(([params])=>params.has('cursor'))).toBe(true)
    expect(container.querySelectorAll('.daymap canvas')).toHaveLength(1)
    expect(container.querySelectorAll('.daymap i')).toHaveLength(0)
    await waitFor(()=>expect(ctx.fillRect).toHaveBeenCalled())
    expect(screen.queryByRole('button',{name:'3 hours'})).toBeNull()
    for(let i=0;i<3;i++) fireEvent.click(screen.getByRole('button',{name:'Zoom in'}))
    expect(screen.getByText('00:00')).toBeInTheDocument()
    expect(screen.getByText('24:00')).toBeInTheDocument()
    expect(container.querySelectorAll('.day-entry')).toHaveLength(8)
    expect(screen.getAllByText(/Android/).length).toBeGreaterThan(0)
    fireEvent.keyDown(screen.getByRole('slider'),{key:'Home'})
    expect(screen.getByRole('slider')).toHaveAttribute('aria-valuenow','0')
  })
})

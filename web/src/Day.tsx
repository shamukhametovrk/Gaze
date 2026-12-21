import { TargetIcon } from './TargetIcon'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Activity, api, errorText, isUnauthorized } from './api'
import './day.css'

const dateKey = (d: Date) => new Date(+d - d.getTimezoneOffset()*60000).toISOString().slice(0,10)
const clock = (ms: number) => new Date(ms).toTimeString().slice(0,8)
const duration = (ms: number) => {
  const s = Math.round(ms/1000)
  return [Math.floor(s/3600), Math.floor(s/60)%60, s%60].map(n => String(n).padStart(2,'0')).join(':')
}
type Segment = { a:number; b:number; item:Activity }
function color(name:string) {
  let hue=0
  for(const c of name) hue=(hue*31+c.charCodeAt(0))%360
  return 'hsl('+hue+' 65% 74%)'
}

// One canvas keeps the full-day overview proportional to the number of devices.
function Overview({tracks,midnight,length,selected,group,selectedDevice}:{
  tracks:Segment[][];midnight:number;length:number;selected:string;group:string;selectedDevice?:string
}) {
  const ref=useRef<HTMLCanvasElement>(null)
  useEffect(()=>{
    const canvas=ref.current!
    function draw() {
      const width=canvas.getBoundingClientRect().width
      if(!width)return
      const ratio=window.devicePixelRatio||1
      const height=tracks.length*13
      canvas.width=Math.round(width*ratio)
      canvas.height=Math.round(height*ratio)
      const ctx=canvas.getContext('2d')
      if(!ctx)return
      ctx.scale(canvas.width/width,canvas.height/height)
      tracks.forEach((list,row)=>{
        for(const s of list){
          const a=Math.max(s.a,midnight),b=Math.min(s.b,midnight+length)
          if(b<=a)continue
          const muted=selected&&(group==='device'?s.item.collector_id!==selectedDevice:
            s.item.target_id!==selected||s.item.target_type!==group)
          ctx.globalAlpha=muted ? 0.2 : 1
          ctx.fillStyle=color(s.item.target_id)
          ctx.fillRect((a-midnight)*width/length,row*13+2,(b-a)*width/length,9)
        }
      })
    }
    draw()
    const observer=typeof ResizeObserver==='undefined'?null:new ResizeObserver(draw)
    observer?.observe(canvas)
    window.addEventListener('resize',draw)
    return ()=>{observer?.disconnect();window.removeEventListener('resize',draw)}
  },[tracks,midnight,length,selected,group,selectedDevice])
  return <canvas ref={ref} aria-hidden="true" style={{display:'block',width:'100%',height:tracks.length*13}}/>
}
function summary(list: Segment[]) {
  let total=0, longest=0, start=0, end=0
  for (const {a,b} of list) {
    if (a>end) start=a
    total+=Math.max(0,b-Math.max(a,end))
    end=Math.max(end,b)
    longest=Math.max(longest,end-start)
  }
  return {total,longest,end}
}

export default function Day({en,logout}:{en:boolean;logout:()=>void}) {
  const t=(ru:string,eng:string)=>en?eng:ru
  const today=dateKey(new Date())
  const [day,setDay]=useState(today)
  const [retry,reload]=useState(0)
  const [result,setResult]=useState<{midnight:number;items:Segment[]}|null>(null)
  const [error,setError]=useState('')
  const [names,setNames]=useState<Record<string,string>>({})
  const midnight=+new Date(day+'T00:00:00')
  const items=result?.midnight===midnight?result.items:null
  const next=new Date(midnight)
  next.setDate(next.getDate()+1)
  const length=+next-midnight
  useEffect(()=>{
    const controller=new AbortController()
    const {signal}=controller
    setResult(null)
    setError('')
    async function load() {
      const stop=Math.min(Date.now(),midnight+length)
      const collectors=stop>midnight ? await api.collectors(new Date(midnight).toISOString(),new Date(stop).toISOString()) : []
      if(!signal.aborted) setNames(Object.fromEntries(collectors.map(c=>[c.collector_id,c.name])))
      const found=new Map<string,Segment>()
      const query=new URLSearchParams({from:new Date(midnight).toISOString(),to:new Date(stop).toISOString(),limit:'500'})
      while(!signal.aborted && stop>midnight){
        const page=await api.history(query,signal)
        for(const item of page.items){
          const a=Math.max(midnight,Date.parse(item.started_at))
          const b=Math.min(stop,Date.parse(item.ended_at))
          if(b>a) found.set(item.interval_id,{a,b,item})
        }
        if(!page.next_cursor) break
        query.set('cursor',page.next_cursor)
      }
      if(!signal.aborted) setResult({midnight,items:[...found.values()].sort((x,y)=>x.a-y.a)})
    }
    load().catch(e=>{if(!signal.aborted){if(isUnauthorized(e)) logout();else setError(errorText(e))}})
    return ()=>controller.abort()
  },[midnight,length,retry,logout])
  function shift(n:number){
    const d=new Date(midnight)
    d.setDate(d.getDate()+n)
    setDay(dateKey(d))
  }
  return <section className="myday">
    <div className="daybar"><h1>{t('Мой день','My day')}</h1>
      <button onClick={()=>shift(-1)} aria-label={t('Вчера','Previous day')}>←</button>
      <input type="date" aria-label={t('Дата','Date')} max={today} value={day} onChange={e=>{if(e.target.value && e.target.validity.valid)setDay(e.target.value)}}/>
      <button onClick={()=>shift(1)} disabled={day>=today} aria-label={t('Следующий день','Next day')}>→</button>
      <button onClick={()=>{setDay(today);reload(v=>v+1)}}>{t('Сегодня','Today')}</button>
    </div>
    {error?<div role="alert">{error} <button onClick={()=>reload(v=>v+1)}>{t('Повторить','Retry')}</button></div>
      :!items?t('Загрузка…','Loading…'):!items.length?t('За этот день нет активности','No activity on this day')
      :<Timeline key={day+retry} {...{items,midnight,length,t,names}}/>}
  </section>
}

function Timeline({items,midnight,length,t,names}:{items:Segment[];midnight:number;length:number;t:(r:string,e:string)=>string;names:Record<string,string>}){
  const stats=useMemo(()=>summary(items),[items])
  const [view,setView]=useState({left:Math.max(midnight,stats.end-1800000),size:1800000})
  const [group,setGroup]=useState('application')
  const [selected,select]=useState('')
  const [detail,show]=useState<Segment>()
  const [scope,setScope]=useState(false)
  const {left,size}=view
  const right=left+size
  const tracks=useMemo(()=>{
    const map=new Map<string,Segment[]>()
    for(const s of items){
      const id=s.item.collector_id
      if(!map.has(id))map.set(id,[])
      map.get(id)!.push(s)
    }
    return [...map.values()]
  },[items])
  const indexed=useMemo(()=>tracks.map(list=>{
    let end=-Infinity
    return list.map(segment=>{
      end=Math.max(end,segment.b)
      return {segment,end}
    })
  }),[tracks])
  function visible(index:typeof indexed[number]) {
    let lo=0,hi=index.length
    while(lo<hi){const mid=(lo+hi)>>>1;if(index[mid].end<=left)lo=mid+1;else hi=mid}
    const first=lo
    hi=index.length
    while(lo<hi){const mid=(lo+hi)>>>1;if(index[mid].segment.a<right)lo=mid+1;else hi=mid}
    return index.slice(first,lo).map(entry=>entry.segment)
  }
  const device=(s:Segment)=>names[s.item.collector_id] || ({windows_agent:'Windows',android:'Android',browser_extension:t('Браузер','Browser')})[s.item.source]+' · '+s.item.collector_id.slice(-6)
  const key=(s:Segment)=>group==='device'?device(s):s.item.target_id
  const groups=new Map<string,Segment[]>()
  for(const s of items){
    if(group!=='device'&&s.item.target_type!==group)continue
    const a=scope?Math.max(s.a,left):s.a,b=scope?Math.min(s.b,right):s.b
    if(b<=a)continue
    const id=key(s)
    if(!groups.has(id))groups.set(id,[])
    groups.get(id)!.push({...s,a,b})
  }
  const ranking=[...groups].map(([id,list])=>({id,count:list.length,time:summary(list).total})).sort((a,b)=>b.time-a.time)
  const denom=ranking.reduce((sum,r)=>sum+r.time,0)
  const plot=useRef<HTMLDivElement>(null)
  const [plotWidth,setPlotWidth]=useState(0)
  useEffect(()=>{
    const node=plot.current!
    setPlotWidth(node.clientWidth)
    if(typeof ResizeObserver==='undefined')return
    const observer=new ResizeObserver(()=>setPlotWidth(node.clientWidth))
    observer.observe(node)
    return ()=>observer.disconnect()
  },[])
  const drag=useRef<{x:number;left:number;scale:number}|null>(null)
  const current=useRef(view)
  const zoom=useRef({frame:0,target:0})
  function stopZoom(){
    cancelAnimationFrame(zoom.current.frame)
    zoom.current.target=0
  }
  function move(x:number,w:number,animating=false){
    if(!animating) stopZoom()
    current.current={left:Math.max(midnight,Math.min(x,midnight+length-w)),size:w}
    setView(current.current)
  }
  useEffect(()=>{
    const el=plot.current!
    const animation=zoom.current
    function wheel(e:WheelEvent){
      e.preventDefault()
      if(drag.current)return
      const rect=el.getBoundingClientRect()
      if(Math.abs(e.deltaX)>Math.abs(e.deltaY)||e.shiftKey){
        const {left,size}=current.current
        const pixels=(e.deltaX||e.deltaY)*(e.deltaMode===1?16:e.deltaMode===2?rect.width:1)
        move(left+pixels*size/rect.width,size)
        return
      }
      if(!e.deltaY)return
      const f=(e.clientX-rect.left)/rect.width
      const factor=Math.exp(Math.max(-.5,Math.min(.5,e.deltaY*(e.deltaMode?0.09:0.003))))
      cancelAnimationFrame(animation.frame)
      const target=Math.max(10000,Math.min(length,(animation.target||current.current.size)*factor))
      animation.target=target
      function tick(){
        const old=current.current
        const diff=target-old.size
        const w=Math.abs(diff)*rect.width/old.size<0.5?target:old.size+diff*.25
        move(old.left+(old.size-w)*f,w,true)
        if(w!==target)animation.frame=requestAnimationFrame(tick)
        else animation.target=0
      }
      animation.frame=requestAnimationFrame(tick)
    }
    el.addEventListener('wheel',wheel,{passive:false})
    return ()=>{el.removeEventListener('wheel',wheel);stopZoom()}
  },[midnight,length])
  function bars(list:Segment[]){
    const from=left, width=size
    return list.map(s=>{
      const a=Math.max(s.a,from),b=Math.min(s.b,from+width)
      if(b<=a)return null
      const name=s.item.target_id
      const muted=selected&&(key(s)!==selected||group!=='device'&&group!==s.item.target_type)
      const style={left:100*(a-from)/width+'%',width:100*(b-a)/width+'%',color:color(name),opacity:muted?.2:1}
      return <button key={s.item.interval_id} style={style}
        title={name+' · '+clock(s.a)+' – '+clock(s.b)} onClick={()=>show(s)}>{(b-a)/width*plotWidth>=48 && <><TargetIcon kind={s.item.target_type} name={name}/>{name}</>}</button>
    })
  }
  return <>
    <div className="daymetrics">{[
      [t('Активность','Active time'),duration(stats.total)],
      [t('Первое событие','First event'),clock(items[0].a)],
      [t('Последнее событие','Last event'),clock(stats.end)],
      [t('Без перерыва, максимум','Longest stretch'),duration(stats.longest)]
    ].map(([label,value])=><div key={label}>{label}<strong>{value}</strong></div>)}</div>
    <div className="daybar"><h2>{clock(left)} — {right===midnight+length?'24:00:00':clock(right)}</h2>
      {[2,0.5].map(factor=>{
        const w=Math.min(length,Math.max(10000,size*factor))
        return <button key={factor} disabled={w===size} onClick={()=>move(left+(size-w)/2,w)}>{factor===2?'−':'+'}</button>
      })}
      <button onClick={()=>move(midnight,length)}>{t('Весь день','Full day')}</button>
      <button onClick={()=>move(stats.end-1800000,1800000)}>{t('Последние 30 минут','Last 30 minutes')}</button>
    </div>
    <div className="daymap" onPointerDown={e=>{
      const rect=e.currentTarget.getBoundingClientRect()
      const x=midnight+(e.clientX-rect.left)*length/rect.width
      const origin=x>=left&&x<=right?left:x-size/2
      move(origin,size)
      e.currentTarget.setPointerCapture(e.pointerId)
      drag.current={x:e.clientX,left:origin,scale:length/rect.width}
    }} onPointerMove={e=>{const d=drag.current;if(d)move(d.left+(e.clientX-d.x)*d.scale,size)}}
      onLostPointerCapture={()=>drag.current=null} onDoubleClick={()=>move(midnight,length)}>
      <Overview {...{tracks,midnight,length,selected,group}} selectedDevice={group==='device'?tracks.find(list=>device(list[0])===selected)?.[0].item.collector_id:undefined}/>
      <span style={{left:100*(left-midnight)/length+'%',width:100*size/length+'%'}}/>
    </div>
    <div className="daylanes">
      <div>{tracks.map(list=><div className="daydevice" key={list[0].item.collector_id} title={list[0].item.collector_id}>{device(list[0])}</div>)}</div>
      <div ref={plot} className="dayplot" onPointerDown={e=>{stopZoom();drag.current={x:e.clientX,left,scale:-size/e.currentTarget.clientWidth}}}
        onPointerMove={e=>{const d=drag.current;if(d&&e.buttons&&(e.currentTarget.hasPointerCapture(e.pointerId)||Math.abs(e.clientX-d.x)>4)){e.currentTarget.setPointerCapture(e.pointerId);move(d.left+(e.clientX-d.x)*d.scale,size)}}}
        onPointerLeave={e=>{if(!e.currentTarget.hasPointerCapture(e.pointerId))drag.current=null}}
        onPointerUp={()=>drag.current=null} onPointerCancel={()=>drag.current=null}>
        <div className="dayticks">{[0,1,2,3].map(n=><span key={n}>{clock(left+size*n/4)}</span>)}</div>
        {tracks.map((list,i)=><div className="daylane" key={list[0].item.collector_id}>{bars(visible(indexed[i]))}</div>)}
      </div>
    </div>
    {detail&&<p><TargetIcon kind={detail.item.target_type} name={detail.item.target_id}/>{detail.item.target_id} · {device(detail)} · {clock(detail.a)} – {clock(detail.b)} · {duration(detail.b-detail.a)} <button onClick={()=>show(undefined)}>×</button></p>}
    <div className="daybar"><h2>{t('Распределение времени','Time breakdown')}</h2>
      <select aria-label={t('Группировка','Group by')} value={group} onChange={e=>{setGroup(e.target.value);select('')}}>
        <option value="application">{t('Приложения','Apps')}</option><option value="website">{t('Сайты','Sites')}</option><option value="device">{t('Устройства','Devices')}</option>
      </select>
      <label><input type="checkbox" checked={scope} onChange={e=>setScope(e.target.checked)}/> {t('Видимый период','Visible range')}</label>
    </div>
    {!ranking.length?t('Нет данных','No data'):ranking.map(r=><button className="dayrank" key={r.id} aria-pressed={selected===r.id}
      onClick={()=>select(selected===r.id?'':r.id)}>
      <span>{group!=='device' && <TargetIcon kind={group==='website'?'website':'application'} name={r.id}/>}{r.id}</span><span>{r.count} {t('инт.','intervals')}</span><span>{(100*r.time/denom).toFixed(1)}%</span><strong>{duration(r.time)}</strong>
      <i style={{width:100*r.time/denom+'%'}}/>
    </button>)}
    <p>{t('Доля от суммы времени групп. В сводке дня пересечения учитываются один раз.','Shares use the sum of group durations. Daily totals count overlaps once.')}</p>
  </>
}

import { TargetIcon } from './TargetIcon'
import { useEffect, useMemo, useRef, useState } from 'react'
import { api, errorText, isUnauthorized } from './api'
import { buckets, colors, hour, keyOf, minute, ranking, summarize, type Group, type Range, type Segment } from './dayData'
import './day.css'

const dateKey = (d: Date) => new Date(+d - d.getTimezoneOffset()*60000).toISOString().slice(0,10)
const clock = (ms: number) => new Date(ms).toTimeString().slice(0,8)
const duration = (ms: number) => {
  const s = Math.round(ms/1000)
  return [Math.floor(s/3600), Math.floor(s/60)%60, s%60].map(n => String(n).padStart(2,'0')).join(':')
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
    <div className="daybar"><h1>{t('Мой','My')} <em>{t('день','day')}</em></h1>
      <button onClick={()=>shift(-1)} aria-label={t('Вчера','Previous day')}>←</button>
      <input type="date" aria-label={t('Дата','Date')} max={today} value={day} onChange={e=>{if(e.target.value && e.target.validity.valid)setDay(e.target.value)}}/>
      <button onClick={()=>shift(1)} disabled={day>=today} aria-label={t('Следующий день','Next day')}>→</button>
      <button onClick={()=>{setDay(today);reload(v=>v+1)}}>{t('Сегодня','Today')}</button>
    </div>
    {error?<div role="alert">{error} <button onClick={()=>reload(v=>v+1)}>{t('Повторить','Retry')}</button></div>
      :!items?<DayLoading t={t}/>:!items.length?t('За этот день нет активности','No activity on this day')
      :<Timeline key={day+retry} {...{items,midnight,length,t,names}}/>}
  </section>
}

type Translate = (ru:string, en:string) => string
function DayLoading({t}:{t:Translate}) {
  const labels = [t('Активность','Active time'), t('Дольше всего подряд','Longest stretch'),
    t('Переключения','Switches'), t('Самый активный час','Busiest hour')]
  return <div role="status" aria-label={t('Загрузка…','Loading…')} className="day-loading">
    <div aria-hidden="true">
      <div className="day-placeholders">{labels.map(text=><section key={text}>
        {text}<strong/><small/>
      </section>)}</div>
      <section className="day-overview">
        <h2>{t('Ритм дня','Daily rhythm')}</h2>
        <div className="day-loading-track"/>
        <div className="day-ticks"><span>00:00</span><span>06:00</span><span>12:00</span><span>18:00</span><span>24:00</span></div>
        <div className="day-loading-line"/>
      </section>
      <div className="day-legend"><div className="day-loading-line"/></div>
      <div className="day-columns">{[0,1].map(i=><section key={i}>
        <div className="day-loading-line"/><div className="day-loading-rows"/>
      </section>)}</div>
    </div>
  </div>
}

const short = (ms:number) => clock(ms).slice(0,5)
const clamp = (x:number,min:number,max:number) => Math.min(max,Math.max(min,x))
function label(r:Range, end:number) {
  const format = r.b-r.a<minute ? clock : short
  return format(r.a)+' – '+(r.b===end?'24:00':format(r.b))
}
const durations = [1,5,15,30,60,120].map(n=>n*minute)

function Chart({runs,day,range,choose,group,palette,t}:{
  runs:Segment[]; day:Range; range:Range; choose:(r:Range)=>void
  group:Group; palette:Map<string,number>; t:Translate
}) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const drag = useRef<{pointer:number; offset:number; view:Range} | null>(null)
  const [preview,setPreview] = useState<Range|null>(null)
  const [width,setWidth] = useState(0)
  const size = range.b-range.a
  const start = day.a
  const span = day.b-day.a
  const visible = preview ?? range
  const step = (width<600?20:10)*minute
  const bars = useMemo(()=>buckets(runs,{a:start,b:start+span},step,group,palette),
    [runs,start,span,step,group,palette])
  useEffect(()=>{
    const node=canvas.current!
    const resize=()=>setWidth(node.getBoundingClientRect().width)
    resize()
    if(typeof ResizeObserver==='undefined') return
    const observer=new ResizeObserver(resize)
    observer.observe(node)
    return ()=>observer.disconnect()
  },[])
  useEffect(()=>{
    const node=canvas.current!
    const ctx=node.getContext('2d')
    if(!ctx || !width) return
    const dpr=window.devicePixelRatio || 1
    const h=126
    node.width=Math.round(width*dpr)
    node.height=h*dpr
    ctx.scale(dpr,dpr)
    const unit=width*step/span
    bars.forEach((bar,i)=>{
      const x=i*unit
      let y=h-4
      ctx.fillStyle='#454759'
      ctx.fillRect(x,y-3,unit*.8,3)
      if(!bar.sum) return
      const length=Math.min(step,span-i*step)
      bar.parts.forEach((part,index)=>{
        if (!part) return
        const height=(h-20)*(bar.active/length)*(part/bar.sum)
        ctx.fillStyle=colors[index]
        ctx.fillRect(x,y-height,unit*.8,height)
        y-=height
      })
    })
  },[bars,width,step,span])
  function move(a:number, length=size) {
    const left=clamp(a,day.a,day.b-length)
    choose({a:left,b:left+length})
  }
  const adjust = (closer:boolean) => {
    const n = closer ? [...durations].reverse().find(n=>n<size) : durations.find(n=>n>size)
    if (!n) return
    move(Math.round((range.a+(size-n)/2)/minute)*minute,n)
  }
  useEffect(()=>{
    const node=canvas.current!.parentElement!
    function wheel(event:WheelEvent) {
      if(event.ctrlKey || !event.deltaY || drag.current) return
      event.preventDefault()
      adjust(event.deltaY<0)
    }
    node.addEventListener('wheel',wheel,{passive:false})
    return ()=>node.removeEventListener('wheel',wheel)
  })
  function pointer(e:React.PointerEvent<HTMLDivElement>) {
    const rect=e.currentTarget.getBoundingClientRect()
    return start+(e.clientX-rect.left)*span/rect.width
  }
  function project(e:React.PointerEvent<HTMLDivElement>) {
    const d=drag.current!
    const snap=size<minute?1:size<15*minute?1000:minute
    const snapped=Math.round((pointer(e)-d.offset)/snap)*snap
    const a=clamp(snapped,d.view.a,d.view.b-size)
    return {a,b:a+size}
  }
  const ticks=width<600?4:8
  return <section className="day-overview">
    <div className="day-heading"><h2>{t('Ритм дня','Daily rhythm')}</h2>
    </div>
    <div className="daymap" role="slider" tabIndex={0} aria-label={t('Выбранное время','Selected time')}
      aria-valuemin={0} aria-valuemax={Math.ceil((day.b-size-day.a)/minute)}
      aria-valuenow={Math.round((visible.a-day.a)/minute)} aria-valuetext={label(visible,day.b)}
      onPointerDown={e=>{
        if(e.button!==0 || drag.current) return
        const x=pointer(e)
        const inside=x>=range.a && x<range.b
        const snap=Math.min(size,hour)
        const offset=inside ? x-range.a : (x-day.a)%snap
        e.currentTarget.setPointerCapture(e.pointerId)
        drag.current={pointer:e.pointerId,offset,view:{a:start,b:start+span}}
        if(!inside) setPreview(project(e))
      }}
      onPointerMove={e=>{if(drag.current?.pointer===e.pointerId) {
        const r=project(e)
        setPreview(old=>old?.a===r.a?old:r)
      }}}
      onPointerUp={e=>{
        if(drag.current?.pointer!==e.pointerId) return
        choose(project(e))
        drag.current=null
        setPreview(null)
      }}
      onLostPointerCapture={()=>{drag.current=null;setPreview(null)}}
      onKeyDown={e=>{
        if(e.key==='Home') move(day.a)
        else if(e.key==='End') move(day.b-size)
        else if(e.key==='ArrowRight'||e.key==='ArrowLeft') move(range.a+(e.key==='ArrowRight'?1:-1)*(e.shiftKey?minute:15*minute))
        else return
        e.preventDefault()
      }}>
      <canvas ref={canvas} aria-hidden="true"/>
      <div className="day-window" style={{left:(visible.a-start)/span*100+'%',width:size/span*100+'%'}}/>
    </div>
    <div className="day-ticks">{Array.from({length:ticks+1},(_,i)=>{
      const at=start+i*span/ticks
      return <span key={i}>{at===day.b?'24:00':short(at)}</span>
    })}</div>
    <div className="day-heading tools">
      <div className="day-options">
        <button aria-label={t('Приблизить','Zoom in')} disabled={size<=minute} onClick={()=>adjust(true)}>+</button>
        {[30,60,120].map(n=><button key={n} aria-pressed={size===n*minute}
        onClick={()=>move(range.a+(size-n*minute)/2,n*minute)}>{n===30?'30 '+t('мин','min'):n/60+' '+t('ч','h')}</button>)}
        <button aria-label={t('Отдалить','Zoom out')} disabled={size>=2*hour} onClick={()=>adjust(false)}>−</button>
      </div>
      <strong>{label(visible,day.b)}</strong>
    </div>
  </section>
}

function Timeline({items,midnight,length,t,names}:{items:Segment[];midnight:number;length:number;t:Translate;names:Record<string,string>}){
  const day=useMemo(()=>({a:midnight,b:midnight+length}),[midnight,length])
  const stats=useMemo(()=>summarize(items,midnight,length),[items,midnight,length])
  const {runs,total,changes,longest,peak,peakTime,end}=stats
  const [range,setRange]=useState(()=>{
    const a=midnight+Math.floor((end-1-midnight)/hour)*hour
    return {a,b:Math.min(day.b,a+hour)}
  })
  const [group,setGroup]=useState<Group>(()=>items.some(s=>s.item.target_type==='application')?'application':'website')
  const [scope,setScope]=useState(false)
  const [search,setSearch]=useState('')
  const [focus,setFocus]=useState('')
  const [page,setPage]=useState(0)
  const [feedPage,setFeedPage]=useState(0)
  const devices=useMemo(()=>{
    const map=new Map<string,string>()
    for(const {item} of runs) {
      if(!map.has(item.collector_id)) map.set(item.collector_id,names[item.collector_id] ||
        ({windows_agent:'Windows',android:'Android',browser_extension:t('Браузер','Browser')})[item.source]+' '+(map.size+1))
    }
    return map
  },[runs,names,t])
  const title=(id:string)=>group==='device'?devices.get(id)!:id
  const all=useMemo(()=>ranking(runs,group,day),[runs,group,day])
  const list=useMemo(()=>scope ? ranking(runs,group,range) : all,[all,runs,group,scope,range])
  const filtered=list.filter(row=>title(row.id).toLowerCase().includes(search.trim().toLowerCase()))
  const palette=useMemo(()=>{
    const ids=all.slice(0,5).map(row=>row.id)
    if(focus && !ids.includes(focus)) ids.splice(4,1,focus)
    return new Map(ids.map((id,i)=>[id,i]))
  },[all,focus])
  const entries=useMemo(()=>runs.filter(s=>s.b>range.a && s.a<range.b && (!focus||keyOf(s,group)===focus)),
    [runs,range,focus,group])
  function choose(r:Range) {setRange(r);setFeedPage(0);if(scope)setPage(0)}
  function move(dir:number){
    const size=range.b-range.a
    const a=clamp(range.a+dir*size,day.a,day.b-size)
    choose({a,b:a+size})
  }
  const pretty=(ms:number)=>{
    if(ms<1000) return t('< 1 сек','< 1 s')
    const seconds=Math.round(ms/1000)
    if(seconds<60) return seconds+' '+t('сек','s')
    return [seconds>=3600 && Math.floor(seconds/3600)+' '+t('ч','h'),seconds%3600>=60 && Math.floor(seconds/60)%60+' '+t('мин','min')].filter(Boolean).join(' ')
  }
  function pager(n:number,index:number,set:(p:number)=>void){
    return n>8?<div className="day-pager"><button disabled={!index} aria-label={t('Назад','Back')} onClick={()=>set(index-1)}>‹</button>
      {index+1} / {Math.ceil(n/8)}<button disabled={(index+1)*8>=n} aria-label={t('Далее','Next')} onClick={()=>set(index+1)}>›</button></div>:null
  }
  return <>
    <div className="daymetrics">
      <section>{t('Активность','Active time')}<strong>{pretty(total)}</strong><small>{short(items[0].a)} – {short(end)}</small></section>
      <button onClick={()=>{setFocus('');choose({a:longest.a,b:longest.b})}}>{t('Дольше всего подряд','Longest stretch')}<strong>{pretty(longest.b-longest.a)}</strong><small>{longest.item.target_id} · {short(longest.a)} ↗</small></button>
      <section>{t('Переключения','Switches')}<strong>{changes}</strong><small>{(changes*hour/total).toLocaleString(t('ru','en'),{maximumFractionDigits:1})} {t('за час активности','per active hour')}</small></section>
      <button onClick={()=>{setFocus('');choose({a:peak,b:Math.min(day.b,peak+hour)})}}>{t('Самый активный час','Busiest hour')}<strong>{label({a:peak,b:Math.min(peak+hour,day.b)},day.b)}</strong><small>{pretty(peakTime)} {t('активности','active')} ↗</small></button>
    </div>
    <Chart {...{runs,day,range,choose,group,palette,t}}/>
    <div className="day-legend">{[...palette].map(([id,i])=><button key={id} title={title(id)} aria-pressed={focus===id}
      onClick={()=>{setFocus(focus===id?'':id);setFeedPage(0)}}><i style={{background:colors[i]}}/>{group!=='device'&&<TargetIcon kind={group} name={id}/>}<span>{title(id)}</span></button>)}
      <span><i style={{background:colors[5]}}/>{t('Остальное','Other')}</span></div>
    <div className="day-columns">
      <section>
        <div className="day-heading"><h2>{t('Куда ушло время','Time breakdown')}</h2>
        <select aria-label={t('Группировка','Group by')} value={group} onChange={e=>{
          setGroup(e.target.value as Group);setSearch('');setFocus('');setPage(0);setFeedPage(0)
        }}><option value="application">{t('Приложения','Apps')}</option><option value="website">{t('Сайты','Sites')}</option><option value="device">{t('Устройства','Devices')}</option></select></div>
        <div className="day-heading tools"><input type="search" aria-label={t('Поиск','Search')} placeholder={t('Поиск','Search')} value={search}
          onChange={e=>{setSearch(e.target.value);setPage(0)}}/><label><input type="checkbox" checked={scope} onChange={e=>{setScope(e.target.checked);setPage(0)}}/>{t('За отрезок','Selection only')}</label></div>
        {!filtered.length && <p>{t('Нет данных','No results')}</p>}
        {filtered.slice(page*8,page*8+8).map(r=>{
          const color=colors[palette.get(r.id)??5]
          return <button className="dayrank" key={r.id} aria-pressed={focus===r.id} title={title(r.id)+' · '+duration(r.time)}
            onClick={()=>{setFocus(focus===r.id?'':r.id);setFeedPage(0)}}>
            {group!=='device'&&<TargetIcon kind={group} name={r.id}/>}<span>{title(r.id)}</span>
            <i><b style={{width:r.time/list[0].time*100+'%',background:color}}/></i><strong>{pretty(r.time)}</strong>
          </button>
        })}
        {pager(filtered.length,page,setPage)}
      </section>
      <section>
        <div className="day-heading"><h2>{label(range,day.b)}</h2><div className="day-pager">
          <button onClick={()=>move(-1)} disabled={range.a<=day.a} aria-label={t('Раньше','Earlier')}>‹</button>
          <button onClick={()=>move(1)} disabled={range.b>=day.b} aria-label={t('Позже','Later')}>›</button>
        </div></div>
        {focus && <button className="day-clear" onClick={()=>{setFocus('');setFeedPage(0)}}>{title(focus)} ×</button>}
        {!entries.length && <p>{t('Нет записей','No entries')}</p>}
        {entries.slice(feedPage*8,feedPage*8+8).map(s=>{
          const a=Math.max(s.a,range.a), b=Math.min(s.b,range.b)
          return <div key={s.item.interval_id} className="day-entry gaze-enter">
            <time>{clock(a)} – {clock(b)}</time><TargetIcon kind={s.item.target_type} name={s.item.target_id}/>
            <span title={s.item.target_id}>{s.item.target_id}<small>{devices.get(s.item.collector_id)}</small></span><strong>{pretty(b-a)}</strong>
          </div>
        })}
        {pager(entries.length,feedPage,setFeedPage)}
      </section>
    </div>
  </>
}

import { createRequire } from 'node:module'
import assert from 'node:assert/strict'
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_PATH || 'playwright')
const browser = await chromium.launch({channel:'chrome'})
try {
  for (const [count,unique] of [[10000,30],[100000,300]]) {
    const page = await browser.newPage({viewport:{width:1280,height:950},locale:'ru-RU',timezoneId:'UTC'})
    page.setDefaultTimeout(10000)
    await page.route('https://day.test/**',async route=>{
      const path = new URL(route.request().url()).pathname
      await route.fulfill({path:'web/dist'+(path==='/'?'/index.html':path)})
    })
    await page.addInitScript(({count,unique})=>{
      const names=['Code.exe','Figma','Chrome.exe','Telegram.exe','Spotify','Excel','Word','Terminal']
      // Prepare serialized pages before navigation timing. All data stays in this tab.
      const pages=[]
      const start = Date.UTC(2026,11,16,7)
      const slot = Math.floor(12*3600000/count)
      for(let offset=0;offset<count;offset+=500) {
        const items=Array.from({length:500},(_,j)=>{
          const i=offset+j
          const a=start+i*slot
          const n=i%4===0 ? (i/4)%unique : (i*13)%5
          return {interval_id:String(i),collector_id:'pc',source:'windows_agent',target_type:'application',
            target_id:names[n] || 'App '+n,started_at:new Date(a).toISOString(),
            ended_at:new Date(a+slot-(i%17===0?10:0)).toISOString(),end_reason:'test'}
        })
        pages.push(JSON.stringify({items,next_cursor:offset+500<count?String(pages.length+1):null}))
      }
      window.fetch=async input=>{
        const url=new URL(input,location.href)
        if(url.pathname==='/api/activity-intervals' && url.searchParams.get('from').startsWith('2026-12-16')){
          window.started ??= performance.now()
          return new Response(pages[Number(url.searchParams.get('cursor'))])
        }
        return Response.json({items:url.pathname==='/api/auth/collectors'?[{collector_id:'pc',name:'Ноутбук'}]:[]})
      }
    },{count,unique})
    await page.clock.setFixedTime(new Date('2026-12-17T10:00:00Z'))
    await page.goto('https://day.test/')
    await page.locator('.daybar input').fill('2026-12-16')
    await page.locator('.day-entry').first().waitFor()
    const load=await page.evaluate(()=>performance.now()-window.started)
    const chart=page.locator('.daymap')
    const box=await chart.boundingBox()
    const before=await chart.getAttribute('aria-valuenow')
    const handle=await page.locator('.day-window').boundingBox()
    await page.mouse.move(handle.x+handle.width/2,handle.y+30)
    await page.mouse.down()
    await page.evaluate(()=>{
      window.framesMs=[]
      const measure=t=>{window.framesMs.push(t);window.raf=requestAnimationFrame(measure)}
      window.raf=requestAnimationFrame(measure)
    })
    await page.mouse.move(box.x+box.width*.36,box.y+30,{steps:100})
    await page.mouse.up()
    const frames=await page.evaluate(()=>{cancelAnimationFrame(window.raf);return window.framesMs})
    const deltas=frames.slice(1).map((t,i)=>t-frames[i]).sort((a,b)=>a-b)
    assert.notEqual(await chart.getAttribute('aria-valuenow'),before)
    assert.equal(await page.locator('.dayrank').count(),8)
    assert.ok(await page.locator('.day-entry').count()<=8)
    console.log({count,unique,loadMs:Math.round(load),frames:frames.length,
      fps:Math.round(1000*deltas.length/(frames.at(-1)-frames[0])),p95ms:deltas[Math.floor(deltas.length*.95)],maxMs:deltas.at(-1)})
    await page.waitForTimeout(300)
    if(process.env.DAY_SHOT && unique===30) await page.screenshot({path:process.env.DAY_SHOT,fullPage:true})
    const search=page.locator('.day-columns input[type=search]')
    await search.fill('App '+(unique-1))
    await page.locator('.dayrank').first().click()
    await page.locator('.day-clear').waitFor()
    assert.equal(await page.locator('.day-options').count(),1)
    await page.getByRole('button',{name:'Приблизить'}).click()
    await page.locator('.daymap').hover()
    await page.mouse.wheel(0,-120)
    await page.waitForTimeout(120)
    assert.equal(await chart.getAttribute('aria-valuemax'),'1425')
    await page.setViewportSize({width:375,height:810})
    await page.waitForTimeout(100)
    assert.equal(await page.evaluate(()=>document.body.scrollWidth),375)
    await page.close()
  }
} finally { await browser.close() }

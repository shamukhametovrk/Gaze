// Three illustrative days. Each minute has at most one active app.
const apps = ['VS Code', 'Figma', 'Браузер', 'Telegram', 'Музыка']
const colors = ['#ff829e', '#ac97ff', '#79d9ee', '#80dfbc', '#f8bf79']
const dates = ['Пн, 14 декабря', 'Вт, 15 декабря', 'Ср, 16 декабря']
const $ = id => document.getElementById(id)
const canvas = document.querySelector('canvas')
const reduced = matchMedia('(prefers-reduced-motion: reduce)')
const pad = n => String(n).padStart(2, '0')
const time = m => pad(Math.floor(m / 60)) + ':' + pad(m % 60)
const duration = m => [m >= 60 && Math.floor(m / 60) + ' ч', m % 60 && m % 60 + ' мин'].filter(Boolean).join(' ')
const number = m => duration(m).replace(/ч|мин/g, unit => '<span>' + unit + '</span>')
const nameOf = i => '<span class="name" style="--color:' + colors[i] + '">' + apps[i] + '</span>'
let day = 2, selected = 10, zoom = false, start, end, rows, bins, longest, peak
let focusRun = false, hovered = -1

function loadDay(index) {
  day = index
  $('date').textContent = dates[day]
  $('next').disabled = day === dates.length - 1
  $('prev').disabled = day === 0
  // Each pair gives an app index and a duration. Negative indices mark breaks.
  const shift = [35, -45, 0][day]
  rows = []
  function block(at, ...pairs) {
    let a = at + shift
    for (const [app, minutes] of pairs) {
      if (app >= 0) rows.push({ a, b:a + minutes, app, minutes })
      a += minutes
    }
  }
  block(439, [3,6],[2,11],[4,7])
  block(502, [3,8],[2,14],[1,24],[2,6],[0,17],[-1,5],[2,6],[0,26],[2,7],[3,4],[0,16],[1,7])
  block(672, [0,76 + day*3],[2,8],[3,6])
  block(814, [1,34],[3,7],[2,4],[1,23],[-1,8],[3,4],[2,12],[0,43],[2,4],[0,7])
  block(995, [2,17],[0,37],[3,9],[1,20],[2,6])
  block(1162, [4,18],[3,6],[2,16])
  block(1270, [3,6],[4,9])
  const counts = apps.map(() => 0)
  const hours = Array(24).fill(0)
  bins = Array.from({length:1440}, () => -1)
  let switches = 0
  longest = rows[0]
  rows.forEach((row,i) => {
    counts[row.app] += row.minutes
    if (row.minutes > longest.minutes) longest = row
    if (i && rows[i-1].b === row.a && rows[i-1].app !== row.app) switches++
    bins.fill(row.app,row.a,row.b)
    for (let m=row.a; m<row.b; m++) hours[Math.floor(m/60)]++
  })
  const total = counts.reduce((a,b) => a+b)
  peak = hours.indexOf(Math.max(...hours))
  $('total').innerHTML = number(total)
  $('span').textContent = time(rows[0].a) + ' — ' + time(rows.at(-1).b)
  $('changes').textContent = switches
  $('rate').textContent = (switches * 60 / total).toLocaleString('ru',{maximumFractionDigits:1}) + ' за час активности'
  $('best').innerHTML = number(longest.minutes)
  $('where').textContent = apps[longest.app] + ' · ' + time(longest.a)
  $('hour').textContent = pad(peak) + '–' + pad(peak+1) + ' ч'
  $('busy').textContent = hours[peak] + ' мин активности'
  $('legend').innerHTML = apps.map((_,i)=>nameOf(i)).join('')
  $('rank').innerHTML = counts.map((minutes,i)=>({minutes,i})).sort((a,b)=>b.minutes-a.minutes)
    .map(({minutes,i})=>`<div class="rank">${nameOf(i)}<div class="bar"><i style="--color:${colors[i]};width:${100*minutes/Math.max(...counts)}%"></i></div><strong>${duration(minutes)}</strong></div>`).join('')
  selectHour(10)
}

function selectHour(hour, run = false) {
  focusRun = run
  selected = Math.max(0,Math.min(23,hour))
  start = zoom ? Math.min(21,Math.max(0,selected-1))*60 : 0
  end = start + (zoom ? 180 : 1440)
  const a = run ? longest.a : selected*60, b = run ? longest.b : a+60
  $('window').textContent = time(a)+' — '+time(b)
  $('back').disabled = !a
  $('forward').disabled = b===1440
  canvas.setAttribute('aria-valuenow',selected)
  canvas.setAttribute('aria-valuetext',$('window').textContent)
  const entries = rows.filter(r=>r.a<b && r.b>a)
  $('feed').innerHTML = entries.map((r,i)=>{
    const from = Math.max(a,r.a), to = Math.min(b,r.b)
    return `<div class="event" style="--delay:${i*25}ms"><time>${time(from)}–${time(to)}</time>${nameOf(r.app)}<strong>${duration(to-from)}</strong></div>`
  }).join('') || '<p>Нет активности</p>'
  $('feed').scrollTop = 0
  const steps = zoom ? 3 : canvas.clientWidth<600 ? 4 : 8
  $('ticks').innerHTML = Array.from({length:steps+1},(_,i)=>'<span>'+time(start+i*(end-start)/steps)+'</span>').join('')
  draw()
}

// One canvas, at most one column per time bucket. No element per event.
function draw() {
  const w = canvas.clientWidth, h = canvas.clientHeight, ratio = devicePixelRatio
  if (canvas.width !== Math.round(w*ratio) || canvas.height !== Math.round(h*ratio)) {
    canvas.width = Math.round(w*ratio)
    canvas.height = Math.round(h*ratio)
  }
  const ctx = canvas.getContext('2d')
  ctx.setTransform(ratio,0,0,ratio,0,0)
  ctx.clearRect(0,0,w,h)
  const unit = w/(end-start)
  const step = zoom ? (w<600?3:2) : (w<600?20:10)
  for (let m=start; m<end; m+=60) {
    const x = (m-start)*unit
    ctx.fillStyle = m===hovered*60 ? '#ffffff12' : '#ffffff0b'
    ctx.fillRect(x,0,m===hovered*60?unit*60:1,h)
  }
  const left = ((focusRun ? longest.a : selected*60)-start)*unit
  const width = (focusRun ? longest.minutes : 60)*unit
  ctx.fillStyle = '#ff829e25'
  ctx.fillRect(left,0,width,h)
  ctx.fillStyle = '#ff829e'
  ctx.fillRect(left,0,width,3)
  for (let m=start; m<end; m+=step) {
    let y = h-4
    const x = (m-start)*unit+1
    ctx.fillStyle = '#454759'
    ctx.fillRect(x,y-3,step*unit-2,3)
    for (let i=m; i<m+step;) {
      const app = bins[i]
      let j=i+1
      while(j<m+step && bins[j]===app) j++
      if (app>=0) {
        const height = (h-20)*(j-i)/step
        ctx.fillStyle = colors[app]
        ctx.fillRect(x,y-height,step*unit-2,height)
        y -= height
      }
      i=j
    }
  }
}
function at(e) {
  const x = (e.clientX-canvas.getBoundingClientRect().left)/canvas.clientWidth
  return Math.floor((start + Math.min(.99999,Math.max(0,x))*(end-start))/60)
}
canvas.onclick = e => { hovered=-1; selectHour(at(e)) }
canvas.onpointermove = e => {
  const hour = at(e)
  if (hour===hovered) return
  hovered=hour
  canvas.title = time(hour*60)+' – '+time(hour*60+60)
  draw()
}
canvas.onpointerleave = () => { hovered=-1; draw() }
canvas.onkeydown = e => {
  const actions = {ArrowLeft:selected-1,ArrowRight:selected+1,Home:0,End:23}
  if (Object.hasOwn(actions,e.key)) { e.preventDefault(); selectHour(actions[e.key]) }
}
$('prev').onclick = () => loadDay(day-1)
$('next').onclick = () => loadDay(day+1)
$('back').onclick = () => selectHour(selected-1)
$('forward').onclick = () => selectHour(selected+1)
$('longest').onclick = () => selectHour(Math.floor(longest.a/60), true)
$('peak').onclick = () => selectHour(peak)
const options = Array.from($('scale').children)
options.forEach((button,i)=>button.onclick=()=>{
  zoom=Boolean(i)
  options.forEach(item=>item.setAttribute('aria-pressed',item===button))
  selectHour(selected, focusRun)
})
loadDay(day)
new ResizeObserver(()=>selectHour(selected, focusRun)).observe(canvas)
if (!reduced.matches) {
  const eye = document.querySelector('gaze-eye')
  const since = performance.now()
  function openEye() {
    const t = performance.now()-since
    eye.draw(gazeClips[0].frame(t))
    if (t<1180) requestAnimationFrame(openEye)
  }
  openEye()
}

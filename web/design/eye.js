// Standalone SVG renderer. Times are in milliseconds, positions in viewBox units.
const gazeClips = [
  { name: 'Пробуждение', duration: 1180, frame: t => ({
    open: rise(t, 400, 780), y: 7 * (1 - smooth(t, 490, 630)),
    pupil: 27 - 4 * smooth(t, 570, 430) + smooth(t, 1000, 180),
  }) },
  { name: 'Моргание', duration: 480, frame: t => ({
    open: 1 - smooth(t, 0, 112) + rise(t, 148, 332),
  }) },
  { name: 'Взгляд', duration: 2400, frame: t => ({
    x: -27 * smooth(t, 140, 180) + 52 * smooth(t, 890, 225) - 25 * smooth(t, 1980, 215),
    y: 6 * smooth(t, 140, 180) - 2 * smooth(t, 890, 225) - 4 * smooth(t, 1980, 215),
    open: 1 - .16 * Math.sin(Math.PI * smooth(t, 865, 240)),
  }) },
  { name: 'Пульс', duration: 2200, frame: t => ({
    light: 1 + .85 * Math.sin(Math.PI * t / 2200) ** 2,
    pupil: 24 - 4 * Math.sin(Math.PI * t / 2200) ** 2,
  }) },
  { name: 'Засыпание', duration: 920, frame: t => ({
    open: 1 - smooth(t, 0, 920), y: 9 * smooth(t, 0, 700),
  }) },
]

function smooth(time, start, duration) {
  const x = Math.min(1, Math.max(0, (time - start) / duration))
  return x * x * (3 - 2 * x)
}

function rise(time, start, duration) {
  const x = Math.min(1, Math.max(0, (time - start) / duration))
  return 1 - (1 - x) ** 4 * (1 + 4 * x)
}

class GazeEye extends HTMLElement {
  constructor() {
    super()
    const root = this.attachShadow({ mode: 'open' })
    root.innerHTML = `
      <style>:host { display:block } svg { display:block; width:100% }</style>
      <svg viewBox="-65 0 386 244" aria-hidden="true">
        <defs>
          <radialGradient id="iris-light">
            <stop offset=".34" stop-color="#ff416a" stop-opacity="0"/>
            <stop offset=".60" stop-color="#ff416a" stop-opacity=".5"/>
            <stop offset=".69" stop-color="#ffb5a3" stop-opacity=".92"/>
            <stop offset=".72" stop-color="#ff174d" stop-opacity=".75"/>
            <stop offset=".82" stop-color="#ff2359" stop-opacity=".32"/>
            <stop offset="1" stop-color="#ff2359" stop-opacity="0"/>
          </radialGradient>
          <linearGradient id="white" x2="0" y2="1">
            <stop stop-color="#b88e98"/><stop offset=".38" stop-color="#f8e9de"/>
            <stop offset="1" stop-color="#efe8dd"/>
          </linearGradient>
          <radialGradient id="iris-color" cy=".35" r=".66">
            <stop stop-color="#7b1037"/><stop offset=".72" stop-color="#d02752"/>
            <stop offset=".94" stop-color="#ff5577"/><stop offset="1" stop-color="#a31240"/>
          </radialGradient>
          <clipPath id="window"><path id="cut"/></clipPath>
        </defs>
        <g id="inside" clip-path="url(#window)">
          <rect width="256" height="244" fill="url(#white)"/>
          <g id="iris">
            <circle r="49" fill="url(#iris-color)"/>
            <circle id="bloom" r="68" fill="url(#iris-light)"/>
            <circle id="pupil" r="24" fill="#151620"/>
            <circle cx="-13" cy="4" r="4.5" fill="#fff5ed" opacity=".92"/>
            <circle cx="-6" cy="10" r="1.7" fill="#fff5ed" opacity=".72"/>
          </g>
        </g>
        <path id="lash" fill="#efe8dd" stroke="#efe8dd" stroke-linejoin="round" stroke-width="1.25"/>
      </svg>`
    for (const id of ['cut', 'inside', 'iris', 'pupil', 'lash', 'bloom']) {
      this[id] = root.getElementById(id)
    }
    this.draw({})
  }

  setColor(color) {
    // Restore the original artwork when no override is selected.
    const tint = (id, mixes) => {
      this.shadowRoot.querySelectorAll('#' + id + ' stop').forEach((stop, i) => {
        stop.style.stopColor = color ? `color-mix(in srgb, ${color}, ${mixes[i]})` : ''
      })
    }
    tint('iris-color', ['black 45%', 'white 0%', 'white 30%', 'black 20%'])
    tint('iris-light', ['white 12%', 'white 12%', 'white 62%', 'white 0%', 'white 5%', 'white 5%'])
  }

  draw({ open = 1, x = 0, y = 0, pupil = 24, light = 1 }, glow = .65) {
    // Both lids meet on the same curve. The iris stays round behind them.
    const a = 161 - 115 * open
    const b = 168 - 32 * open
    const edge = `M16 116 C84 ${a} 170 ${b} 239 123`
    const overlap = Math.min(1, open * 10)
    const aperture = `M16 116 C84 ${a - overlap} 170 ${b - overlap} 239 123`
    this.cut.setAttribute('d', aperture + ` C170 ${168 + 41 * open} 84 ${161 + 40 * open} 16 116Z`)
    this.inside.style.opacity = Math.min(1, open * 12)
    this.lash.setAttribute('d', edge + ` Q247 114 236 117 C170 ${b - 3} 105 ${a - 18} 25 ${118 - 45 * open}
      Q16 ${117 - 38 * open} 25 ${121 - 40 * open} Q48 ${133 - 64 * open} 71 ${139 - 59 * open}
      Q44 ${128 - 41 * open} 16 112 Q12 114 16 116Z`)
    this.iris.setAttribute('transform', `translate(${141 + x} ${104 + y})`)
    this.pupil.setAttribute('r', pupil)
    this.bloom.style.opacity = Math.min(1, glow * light * .83)
  }
}
customElements.define('gaze-eye', GazeEye)


function gazeTarget(eye,event) {
  const rect = eye.getBoundingClientRect()
  const dx = (event.clientX - rect.left) / rect.width - 206 / 386
  const dy = (event.clientY - rect.top) / rect.height - 104 / 244
  const scale = Math.hypot(.26, dx, dy)
  const x = 35 * dx / scale
  // Follow the slope of the lid so the pupil stays visible on the right.
  return { x, y: x * .26 + (dy < 0 ? 9 : 25) * dy / scale }
}

// The loading screen, login and header share one opening per page.
let wakeStart
const pointer = { x: 0, y: 0 }
let cursor = null

class GazeLogo extends GazeEye {
  connectedCallback() {
    const [wake, blink] = gazeClips
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)')
    const events = new AbortController()
    const options = {signal:events.signal}
    const svg = this.shadowRoot.querySelector('svg')
    wakeStart ??= performance.now()
    let last = performance.now()
    let frame, timer, blinkStart

    const schedule = () => {
      if (!frame && !motion.matches && !document.hidden) frame = requestAnimationFrame(paint)
    }
    const paint = now => {
      frame = undefined
      if (now - wakeStart < wake.duration) {
        this.draw(wake.frame(now - wakeStart))
        last = now
        schedule()
        return
      }
      const target = cursor ? gazeTarget(svg, cursor) : {x:0, y:0}
      const ease = 1 - Math.exp(-Math.min(40, Math.max(0,now-last)) / 65)
      last = now
      pointer.x += (target.x-pointer.x)*ease
      pointer.y += (target.y-pointer.y)*ease
      if (now - blinkStart >= blink.duration) blinkStart = undefined
      const open = blinkStart === undefined ? 1 : blink.frame(now-blinkStart).open
      this.draw({...pointer,open})
      if (blinkStart !== undefined || Math.hypot(target.x-pointer.x,target.y-pointer.y) > .02) schedule()
      if (blinkStart === undefined && timer === undefined) {
        timer = setTimeout(() => {
          timer = undefined
          blinkStart = performance.now()
          schedule()
        }, 4000 + Math.random()*4000)
      }
    }
    const stop = () => {
      cancelAnimationFrame(frame)
      clearTimeout(timer)
      frame = timer = blinkStart = undefined
    }
    const sync = () => {
      stop()
      if (motion.matches) this.draw({})
      else if (!document.hidden) paint(performance.now())
    }
    const reset = () => { cursor = null; schedule() }
    window.addEventListener('pointermove', e => {
      if (e.pointerType !== 'mouse') return
      cursor = {clientX:e.clientX, clientY:e.clientY}
      schedule()
    }, options)
    window.addEventListener('blur', reset, options)
    document.documentElement.addEventListener('pointerleave', reset, options)
    window.addEventListener('resize', schedule, options)
    window.addEventListener('scroll', schedule, options)
    document.addEventListener('visibilitychange', sync, options)
    motion.addEventListener('change', sync, options)
    this.dispose = () => { stop(); events.abort() }
    sync()
  }

  disconnectedCallback() { this.dispose() }
}
customElements.define('gaze-logo-eye', GazeLogo)

// Nexus and Arcana on the page: their canvases, the bubble with a line, the place to poke. What moves is driven by stage.js.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { onWrite } from '../api.js'
import { momentOfDay, momentOfTick, momentOfVisit, momentOfWrite, movedTask, pickLine } from './choose.js'
import { layout, onPage, phoneHeader } from './layout.js'
import { LINES } from './lines.js'
import { onMoment } from './moments.js'
import { createStage } from './stage.js'
import './twins.css'

const NAMES = { nexus: 'Нексус', arcana: 'Аркана' }
const LAST = 'twins_said', MOVED = 'twins_moved', VISIT = 'twins_visit', CROWN = 'twins_crown', OFF = 'twins_off'
const read = (key, or) => { try { return JSON.parse(localStorage.getItem(key)) ?? or } catch { return or } }
const keep = (key, value) => { try { localStorage.setItem(key, JSON.stringify(value)) } catch { /* приватный режим */ } }

// the text must lie inside the bubble's line, not in its box
function fit(box, words) {
  const path = box.querySelector('path')
  box.style.paddingBlock = ''
  const from = parseFloat(getComputedStyle(box).paddingTop)
  const inside = () => {
    const back = path.getScreenCTM()?.inverse()
    if (!back) return true
    const range = document.createRange()
    range.selectNodeContents(words)
    return [...range.getClientRects()].every((r) => [[r.left - 4, r.top + 3], [r.right + 4, r.top + 3], [r.left - 4, r.bottom - 3], [r.right + 4, r.bottom - 3]]
      .every(([x, y]) => path.isPointInFill(new DOMPoint(x, y).matrixTransform(back))))
  }
  for (let y = from; y <= from + 40; y += 2) { box.style.paddingBlock = `${y}px`; if (inside()) break }
}

export function Twins({ night, carrier, scrollRef, section, tab, header, day, wide, hour, weather }) {
  const canvases = { nexus: useRef(null), arcana: useRef(null) }
  const bubble = useRef(null), words = useRef(null), poke = useRef(null)
  const stage = useRef(null)
  const page = useRef({})
  const probe = useRef(null)                 // as high as the phone's notch
  const [line, setLine] = useState(null)
  const [here, setHere] = useState(false)
  const quiet = useRef(0)                    // the timer that takes the bubble away
  const later = useRef(0)                    // the next word of the greeting, dropped by anything she does
  const [peek, setPeek] = useState(false)
  const name = night ? 'arcana' : 'nexus'
  const now = useRef({})
  now.current = { night, name, wide, day, hour, weather, header, section }

  const speak = useCallback((key, lines, who = now.current.name) => {
    const said = read(LAST, {})
    const slot = `${who}.${key}`
    const text = pickLine(lines, said[slot])
    keep(LAST, { ...said, [slot]: text })
    setLine((x) => ({ text, who, id: (x?.id || 0) + 1 }))
    clearTimeout(quiet.current)
    quiet.current = setTimeout(() => { setLine((x) => x && { ...x, over: true }); setPeek(false) }, 2600 + text.length * 70)
  }, [])

  const say = useCallback((key) => {
    clearTimeout(later.current)
    const all = LINES[now.current.name]
    let moment = all[key]
    if (!moment) return
    // a poke is answered now with a joke, now with what helps
    if (key === 'poke') {
      const said = read(LAST, {})
      const turn = (said.turn || 0) + 1
      keep(LAST, { ...said, turn })
      if (turn % 2 === 0) { key = 'tip'; moment = all.tip }
    }
    if (Array.isArray(moment)) {
      const said = read(LAST, {})
      const n = ((said[`${now.current.name}.${key}.n`] ?? -1) + 1) % moment.length
      keep(LAST, { ...said, [`${now.current.name}.${key}.n`]: n })
      moment = moment[n]
      key = `${key}${n}`
    }
    if (!now.current.wide && !now.current.header) setPeek(true)       // a low header: the twin looks in for the line
    const go = () => { if (stage.current?.act(moment)) speak(key, moment.lines) }
    if (!now.current.wide && !now.current.header) setTimeout(go, 60)
    else go()
  }, [speak])

  // ── the stage ──
  useEffect(() => {
    if (read(OFF, 0)) return undefined          // the browser scenarios of other screens draw without them
    const made = createStage({ nexus: canvases.nexus.current, arcana: canvases.arcana.current }, {
      night: now.current.night,
      onReady: (who) => { if (who === now.current.name) setHere(true); carrier.current = made; window.dispatchEvent(new Event('twins-ready')) },
      onLeave: (who) => { clearTimeout(later.current); speak('throw', LINES[who].throw.lines, who) },
      onSleepy: (who) => speak('sleepy', LINES[who].sleepy.lines, who),
      onGone: (who) => setLine((x) => (x?.who === who ? { ...x, over: true } : x)),
      onLand: (who, caught) => {
        if (!caught) return
        const got = LINES[who].got
        made.face(got.face, got.then)
        speak('got', got.lines, who)
      },
      onPlace: (who, at, rig, opacity) => {
        const put = (el, x, y, w, h) => { if (el) Object.assign(el.style, { left: `${x}px`, top: `${y}px`, width: w && `${w}px`, height: h && `${h}px` }) }
        const flip = who === 'arcana'
        const [hx, hy] = at.wide ? onPage(rig, at, flip ? 545 : 425, 176) : onPage(rig, at, flip ? 300 : 690, 210)
        const box = bubble.current
        if (box) { box.dataset.side = who; put(box, flip ? hx - box.offsetWidth : hx, Math.max(at.wide ? at.title + 44 : 8, hy - (at.wide ? box.offsetHeight + 26 : 0))) }
        const [x0, y0] = onPage(rig, at, flip ? 300 : 340, 190)
        const [x1, y1] = onPage(rig, at, flip ? 690 : 740, at.wide ? 1300 : 660)
        if (poke.current) poke.current.style.pointerEvents = opacity > .5 ? '' : 'none'      // the cards have come over him
        put(poke.current, Math.max(0, x0), Math.max(0, y0), x1 - Math.max(0, x0), y1 - Math.max(0, y0))
      },
    })
    stage.current = made
    made.setPage(page.current)
    return () => { made.destroy(); stage.current = null; if (carrier.current === made) carrier.current = null }
    // the stage is made once; the page is told to it below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // ── the page around them ──
  useLayoutEffect(() => {
    const tell = () => {
      const root = document.documentElement
      const safeTop = probe.current?.offsetHeight || 0
      const box = { width: window.innerWidth, height: window.innerHeight, safeTop, visible: wide || header || peek }
      root.style.setProperty('--twin-header', `${phoneHeader(safeTop)}px`)
      const at = layout({ ...box, name })
      root.style.setProperty('--twin', `${at.column}px`)
      if (at.wide) { root.style.setProperty('--twin-head', `${at.head}px`); root.style.setProperty('--twin-title', `${at.title}px`) }
      page.current = box
      stage.current?.setPage(box)
    }
    tell()
    window.addEventListener('resize', tell)
    return () => window.removeEventListener('resize', tell)
  }, [header, wide, peek, name])
  useEffect(() => {
    const el = scrollRef.current
    if (!el) return undefined
    const move = () => stage.current?.scroll(now.current.header ? el.scrollTop : 0)
    move()
    el.addEventListener('scroll', move, { passive: true })
    return () => el.removeEventListener('scroll', move)
  }, [scrollRef, header])

  // ── the knots and the charms: the things of the day, five at most; how many there are in all stands in the menu ──
  const plan = day?.plan || []
  const left = plan.filter((x) => !x.done).length
  const done = plan.length - left
  useEffect(() => {
    if (!here || !day) return
    if (night) stage.current?.count('arcana', Math.min(5, plan.length), plan.length > 5 ? Math.floor(done / plan.length * 5) : done)
    else stage.current?.count('nexus', Math.min(5, left))
  }, [here, day, night, left, done, plan.length])

  // ── what she does ──
  const asked = useRef(0)
  useEffect(() => onMoment((key, data) => {
    // the line for writing is touched many times an hour
    if (key === 'add' && Date.now() - asked.current < 90000) return
    if (key === 'add') asked.current = Date.now()
    if (key === 'tick') { say(momentOfTick(data.plan, data.done)); return }
    say(key)
  }), [say])
  useEffect(() => onWrite((write) => {
    if (write.done !== 'sent') { if (write.done === 'failed') say('failed'); else say('queued'); return }
    const today = now.current.day?.date
    const id = movedTask(write, today)
    let movedTimes = 0
    if (id) {
      const all = read(MOVED, {})
      movedTimes = (all[id] || 0) + 1
      const rest = Object.entries(all).filter(([k]) => k !== id).slice(-60)
      keep(MOVED, Object.fromEntries([...rest, [id, movedTimes]]))
    }
    const key = momentOfWrite(write, { today, movedTimes })
    if (key) say(key)
  }), [say])
  // a section opened: each has its own words
  const first = useRef(true)

  useEffect(() => {
    if (first.current) { first.current = false; return }
    if (section) say(section)
    else say(tab === 'day' ? 'home' : tab)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [section, tab])

  // ── the greeting, once the twin and the day are here ──
  const greeted = useRef(false)
  useEffect(() => {
    if (!here || !day || greeted.current) return
    greeted.current = true
    const visit = read(VISIT, 0)
    const daysAway = visit ? (Date.now() - visit) / 86400000 : 0
    keep(VISIT, Date.now())
    const facts = { night, hour, daysAway, plan: plan.length, waiting: (day.waiting || []).length, weather }
    later.current = setTimeout(() => {
      // once in a while he comes in the crown he lost; the next day it is lost again
      const crowned = !night && read(CROWN, 0) !== day.date && daysAway > .3 && Math.random() < .08
      if (crowned) keep(CROWN, day.date)
      say(crowned ? 'crown' : section || momentOfVisit(facts))
      const next = !section && momentOfDay({ plan, waiting: day.waiting || [] })
      // the day, and then one thing that helps
      later.current = setTimeout(() => {
        if (next) say(next)
        later.current = setTimeout(() => say('tip'), next ? 14000 : 0)
      }, 6500)
    }, 900)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [here, day])
  // the other mode opened later
  useEffect(() => {
    const ready = () => setHere(!!stage.current?.ready())
    window.addEventListener('twins-ready', ready)
    return () => window.removeEventListener('twins-ready', ready)
  }, [])

  // left alone, they do something small and say nothing
  useEffect(() => {
    const timer = setInterval(() => { if (!document.hidden && !bubble.current?.classList.contains('on')) stage.current?.idle(now.current.night ? now.current.hour >= 5 && now.current.hour < 11 : now.current.hour >= 23 || now.current.hour < 5) }, 24000)
    return () => clearInterval(timer)
  }, [])
  // she sits and does nothing for a while: one thing that helps, not more often than every twenty minutes
  useEffect(() => {
    let touched = Date.now(), helped = Date.now()
    const touch = () => { touched = Date.now() }
    const timer = setInterval(() => {
      const t = Date.now()
      if (document.hidden) { touched = t; return }
      if (t - touched > 4 * 60000 && t - helped > 20 * 60000) { helped = t; say('tip') }
    }, 30000)
    const on = ['pointerdown', 'keydown', 'wheel']
    on.forEach((k) => window.addEventListener(k, touch, { passive: true }))
    return () => { clearInterval(timer); on.forEach((k) => window.removeEventListener(k, touch)) }
  }, [say])
  useEffect(() => () => { clearTimeout(quiet.current); clearTimeout(later.current) }, [])
  useLayoutEffect(() => { if (line && !line.over) { fit(bubble.current, words.current); stage.current?.replace() } }, [line, wide])

  useLayoutEffect(() => {
    document.documentElement.classList.toggle('with-twins', here)
    return () => document.documentElement.classList.remove('with-twins')
  }, [here])

  return (
    <div className={`twins${wide ? ' wide' : ''}${peek ? ' peek' : ''}`}>
      <i ref={probe} className="notch" aria-hidden="true" />
      <canvas ref={canvases.nexus} aria-hidden="true" />
      <canvas ref={canvases.arcana} aria-hidden="true" />
      {here && (wide || header) && (
        <button ref={poke} type="button" className="twin-poke" onClick={() => say('poke')}
          aria-label={NAMES[name]} />
      )}
      <div ref={bubble} className={`twin-says${line && !line.over ? ` on b${line.id % 2}` : ''}`} role="status">
        <svg aria-hidden="true" viewBox="0 0 240 170" preserveAspectRatio="none">
          <path d="M120 4C190 2 236 26 236 68C236 110 194 134 124 135C108 135 92 134 78 131C66 146 48 160 22 167C36 153 43 139 44 121C18 111 4 92 4 68C4 28 52 5 120 4Z"
            fill="#fff" stroke="#1a1a2b" strokeWidth="2.5" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
        </svg>
        <span ref={words}>{line?.text}</span>
      </div>
    </div>
  )
}

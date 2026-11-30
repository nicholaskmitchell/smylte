// The Today split (TodayView, layout.css), measured in a real browser: the day
// pane's default width beside the calendar, the calendar pane scrolling on its
// own, the divider's drag, and the centred alternative. jsdom computes no
// layout, so none of this can be asked there.
//
// The frame and the panes are markup in the shape AppNav and TodayView render
// (see test/browser-measure.ts on why markup); the divider and the width it
// keeps are the real ones (PaneDivider, useSplit), because the drag is what is
// under test. TodayView.test.tsx holds the shape to the component.
import { useEffect } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { PaneDivider } from './components/PaneDivider'
import { splitKey, useSplit } from './split'
import { box, viewport } from './test/browser-measure'

let root: Root | null = null
let host: HTMLElement | null = null

beforeEach(() => {
  document.body.innerHTML = ''
  localStorage.removeItem(splitKey('today'))
})
afterEach(() => {
  root?.unmount()
  host?.remove()
  root = null
  host = null
  localStorage.removeItem(splitKey('today'))
})

const ROWS = Array.from({ length: 24 }, (_, i) => i + 1)
const EVENTS = Array.from({ length: 8 }, (_, i) => i + 1)
const DAYS = ['Monday, August 10', 'Tuesday, August 11', 'Thursday, August 13',
  'Friday, August 14', 'Saturday, August 15', 'Sunday, August 16']

function Agenda() {
  return (
    <div className="today-agenda">
      {EVENTS.map((i) => (
        <div className="agenda-ev" key={i}><span className="t">{8 + i}:00</span><span>Event {i}</span></div>
      ))}
    </div>
  )
}

function Frame({ folded, centred, onReady }: {
  folded: boolean; centred: boolean; onReady: () => void
}) {
  const split = useSplit('today')
  useEffect(onReady, [onReady])
  const isSplit = !centred
  return (
    <div className="shell" data-layout="sidebar">
      <div className="frame" data-nav={folded ? 'folded' : undefined}>
        <nav className={`appnav${folded ? ' collapsed' : ''}`} aria-label="Views">
          <div className="appnav-head">
            {!folded && <span className="brand">Smylte<span className="dot">.</span></span>}
            <button className="icon-btn appnav-fold">{folded ? '»' : '«'}</button>
          </div>
          <div className="appnav-slot" />
        </nav>
        <div className="frame-main">
          <div className="work today-work" data-split={isSplit ? '' : undefined}
            style={isSplit ? split.style : undefined}>
            <div className="content today-pane" id="today-day-pane"
              data-cols={isSplit ? 'split' : 'two'} data-wide={centred ? 'centred' : undefined}>
              <div className="content-head today-head fn-head">
                <div className="fn-date"><span className="fn-weekday">Monday</span><span className="fn-day">Aug 10</span></div>
                <svg className="day-drawing fn-drawing" viewBox="0 0 160 200" />
              </div>
              <section className="focus-card">
                <button type="button" className="focus-card__title"><span className="focus-card__text">Write the report</span></button>
                <div className="focus-card__foot"><button type="button" className="btn focus-card__go">Start working</button></div>
              </section>
              <div className="fn-list-head">
                <div className="fn-head-text"><span className="content-title">Today</span><span className="content-sub today-count">24 on the day</span></div>
                <div className="fn-head-tools"><button type="button" className="today-linkish fn-plan">Plan my day</button></div>
              </div>
              <div className="scroll"><div className="today-cols"><div className="today-main">
                <section className="today-day"><ul className="today-list">
                  {ROWS.map((i) => (
                    <li className="today-row" key={i}><button className="check">✓</button><span className="today-title">Task {i}</span></li>
                  ))}
                </ul></section>
              </div>
              {centred && (
                <aside className="today-side" aria-label="On the calendar">
                  <div className="label section-label">On the calendar</div><Agenda />
                </aside>
              )}
              </div></div>
              <div className="composer-foot"><form className="quickadd today-add">
                <input className="input" placeholder="Add to today" /><button type="button" className="btn">Add</button>
              </form></div>
            </div>
            {isSplit && (
              <PaneDivider id="today" controls="today-day-pane" onCommit={split.commit} label="Resize" />
            )}
            {isSplit && (
              <aside className="today-cal" tabIndex={0} aria-label="On the calendar">
                <div className="label section-label">On the calendar</div>
                <div className="today-days">
                  {DAYS.map((d) => (
                    <section className="today-day-group" key={d}>
                      <h3 className="label section-label today-day-head">{d}</h3>
                      <Agenda />
                    </section>
                  ))}
                </div>
              </aside>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

/** Mount the frame at a width and wait until it is measurable. */
async function frame(w: number, { folded = false, centred = false } = {}) {
  await viewport(w, 900)
  host = document.createElement('div')
  document.body.appendChild(host)
  let ready = false
  root = createRoot(host)
  root.render(<Frame folded={folded} centred={centred} onReady={() => { ready = true }} />)
  for (let i = 0; i < 200 && !ready; i++) await new Promise((r) => setTimeout(r, 5))
  expect(ready, 'the frame mounted').toBe(true)
  await document.fonts.ready
  await new Promise(requestAnimationFrame)
  await new Promise(requestAnimationFrame)
  const q = (sel: string) => host!.querySelector<HTMLElement>(sel)!
  return {
    work: q('.today-work'), day: q('.today-pane'), divider: q('.pane-divider'), cal: q('.today-cal'),
    main: q('.frame-main'),
  }
}

/** A pointer drag of the divider by `dx`. The capture is the browser's to
 *  give, and a script's pointer has none, so it is stood in for; the drag
 *  ends as a real one does, with the capture lost. */
async function drag(divider: HTMLElement, dx: number) {
  divider.setPointerCapture = () => {}
  const x = box(divider).left + 4
  const y = box(divider).top + 100
  const at = (type: string, clientX: number) => divider.dispatchEvent(new PointerEvent(type, {
    bubbles: true, cancelable: true, composed: true, pointerId: 1, isPrimary: true,
    button: 0, buttons: type === 'lostpointercapture' ? 0 : 1, clientX, clientY: y,
  }))
  at('pointerdown', x)
  at('pointermove', x + dx / 2)
  at('pointermove', x + dx)
  at('lostpointercapture', x + dx)
  await new Promise(requestAnimationFrame)
  await new Promise(requestAnimationFrame)
}

/** Nothing spills sideways, and the panes are in order inside the column. */
function inOrder({ work, day, divider, cal, main }: Awaited<ReturnType<typeof frame>>) {
  expect(work.scrollWidth, 'the split overflows').toBeLessThanOrEqual(work.clientWidth)
  const [d, v, c, m] = [box(day), box(divider), box(cal), box(main)]
  expect(d.right).toBeLessThanOrEqual(v.left + 0.5)
  expect(v.left).toBeLessThanOrEqual(c.left + 0.5)
  expect(c.right).toBeLessThanOrEqual(m.right + 0.5)
  expect(v.w).toBeCloseTo(8, 0)
}

/** What the day takes with no saved width: its measure and gutters, unless
 *  that would leave the calendar under 320px. Read off the page, not assumed. */
function defaultDay(f: Awaited<ReturnType<typeof frame>>): number {
  const css = getComputedStyle(f.day)
  const gutter = parseFloat(css.getPropertyValue('--gutter'))
  const measure = parseFloat(css.getPropertyValue('--measure'))
  expect(gutter, 'vacuity: a gutter').toBeGreaterThan(0)
  expect(measure, 'vacuity: a measure').toBeGreaterThan(0)
  return Math.min(measure + 2 * gutter, box(f.main).w - 320 - 8)
}

describe('the Today split', () => {
  it('gives the day its measure, short of leaving the calendar under 320px, at 1440', async () => {
    const f = await frame(1440)
    expect(box(f.main).w, 'the column at 1440 with the sidebar open').toBeCloseTo(1204, 0)
    expect(defaultDay(f), 'vacuity: the calendar is what limits the day here')
      .toBeCloseTo(1204 - 328, 0)
    expect(box(f.day).w).toBeCloseTo(defaultDay(f), 0)
    expect(box(f.cal).w).toBeCloseTo(320, 0)
    inOrder(f)
  })

  it.each([[1920, false], [1440, true]] as const)(
    'gives the day its measure and gutters at %i (folded: %s)', async (w, folded) => {
      const f = await frame(w, { folded })
      const gutter = parseFloat(getComputedStyle(f.day).getPropertyValue('--gutter'))
      const measure = parseFloat(getComputedStyle(f.day).getPropertyValue('--measure'))
      expect(box(f.day).w).toBeCloseTo(measure + 2 * gutter, 0)
      expect(box(f.cal).w, 'vacuity: the calendar has more than its least').toBeGreaterThan(320)
      inOrder(f)
    })

  it('scrolls the calendar on its own, the whole height of the window', async () => {
    const f = await frame(1440)
    const w = box(f.work)
    const c = box(f.cal)
    expect(Math.abs(c.top - w.top)).toBeLessThanOrEqual(0.5)
    expect(Math.abs(c.bottom - w.bottom)).toBeLessThanOrEqual(0.5)
    expect(Math.abs(w.bottom - 900), 'vacuity: the frame is the window').toBeLessThanOrEqual(0.5)
    expect(getComputedStyle(f.cal).overflowY).toBe('auto')
    expect(f.cal.scrollHeight, 'vacuity: the calendar is taller than the window')
      .toBeGreaterThan(f.cal.clientHeight + 200)
    const head = host!.querySelector('.fn-date')!
    const label = f.cal.querySelector('.section-label')!
    const [headTop, labelTop] = [box(head).top, box(label).top]
    f.cal.scrollTop = 200
    await new Promise(requestAnimationFrame)
    expect(box(label).top).toBeCloseTo(labelTop - 200, 0)
    expect(box(head).top, 'the day moved with the calendar').toBe(headTop)
    expect(f.day.scrollTop).toBe(0)
  })

  it.each([[1100, false], [1440, false], [1920, false], [1440, true], [1920, true]] as const)(
    'fits at %i (folded: %s), at the default and at either limit', async (w, folded) => {
      const f = await frame(w, { folded })
      inOrder(f)
      await drag(f.divider, -4000)
      inOrder(f)
      await drag(f.divider, 4000)
      inOrder(f)
    })

  it('stops at 480px for the day and 280px for the calendar', async () => {
    const f = await frame(1440)
    await drag(f.divider, -4000)
    expect(box(f.day).w).toBeCloseTo(480, 0)
    await drag(f.divider, 4000)
    expect(box(f.day).w).toBeCloseTo(1204 - 8 - 280, 0)
    expect(box(f.cal).w).toBeCloseTo(280, 0)
  })

  it('follows a drag, and keeps the width', async () => {
    const f = await frame(1440)
    const before = box(f.day).w
    await drag(f.divider, -100)
    expect(box(f.day).w).toBeCloseTo(before - 100, 0)
    expect(localStorage.getItem(splitKey('today'))).toBe(String(Math.round(before - 100)))
    expect(f.divider).toHaveAttribute('aria-valuenow', String(Math.round(before - 100)))
    inOrder(f)
  })

  it('reads the day at its own width, whatever width it is', async () => {
    const f = await frame(1920, { folded: true })
    await drag(f.divider, 4000)
    expect(box(f.day).w, 'vacuity: the day is wider than its measure').toBeGreaterThan(1300)
    const gutter = parseFloat(getComputedStyle(f.day).getPropertyValue('--gutter'))
    const head = host!.querySelector('.fn-list-head')!
    expect(parseFloat(getComputedStyle(head).paddingRight)).toBeCloseTo(gutter, 0)
    expect(parseFloat(getComputedStyle(host!.querySelector('.today-pane > .scroll')!).paddingRight))
      .toBeCloseTo(0, 0)
  })
})

describe('Today centred', () => {
  it('sets the column in the middle of the pane at 1920', async () => {
    await frame(1920, { centred: true })
    const pane = host!.querySelector<HTMLElement>('.today-pane')!
    // Against the pane's client box, so a scrollbar (Field notes scrolls the
    // pane) is not counted as room on the right.
    const inner = { left: box(pane).left + pane.clientLeft, right: box(pane).left + pane.clientLeft + pane.clientWidth }
    const content = (el: Element) => {
      const css = getComputedStyle(el)
      return { left: box(el).left + parseFloat(css.paddingLeft), right: box(el).right - parseFloat(css.paddingRight) }
    }
    for (const sel of ['.content-head', '.fn-list-head', '.composer-foot', '.scroll']) {
      const c = content(host!.querySelector(`.today-pane > ${sel}`)!)
      const left = c.left - inner.left
      const right = inner.right - c.right
      expect(left, `vacuity: ${sel} is held to a measure`).toBeGreaterThan(100)
      expect(Math.abs(left - right), `${sel} is off centre`).toBeLessThanOrEqual(1)
    }
    const card = box(host!.querySelector('.today-pane > .focus-card')!)
    expect(Math.abs((card.left - inner.left) - (inner.right - card.right)), 'the focus card is off centre')
      .toBeLessThanOrEqual(1)
    expect(host!.querySelector('.pane-divider')).toBeNull()
    expect(getComputedStyle(host!.querySelector('.today-cols')!).display).toBe('grid')
  })
})

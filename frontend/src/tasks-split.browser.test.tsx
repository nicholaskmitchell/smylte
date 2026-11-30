// The Tasks split (TasksView, layout.css), measured in a real browser: the list
// pane's width and its limits, the divider's drag, and the empty pane's
// drawing. jsdom computes no layout, so none of this can be asked there.
//
// The frame and the panes are markup in the shape AppNav and TasksView render
// (see test/browser-measure.ts on why markup); the divider and the width it
// keeps are the real ones (PaneDivider, useSplit), because the drag is what is
// under test. TasksView.split.test.tsx holds the shape to the component.
import { useEffect } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { PaneDivider } from './components/PaneDivider'
import { splitKey, useSplit } from './split'
import { applyDesign } from './appearance'
import { box, viewport } from './test/browser-measure'

let root: Root | null = null
let host: HTMLElement | null = null

beforeEach(() => {
  document.body.innerHTML = ''
  localStorage.removeItem(splitKey('tasks'))
})
afterEach(() => {
  root?.unmount()
  host?.remove()
  root = null
  host = null
  localStorage.removeItem(splitKey('tasks'))
})

function Frame({ folded, onReady }: { folded: boolean; onReady: () => void }) {
  const split = useSplit('tasks')
  useEffect(onReady, [onReady])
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
          <div className="work" data-split="" style={split.style}>
            <div className="content" id="tasks-list-pane" data-pane="list">
              <div className="content-head">
                <span className="content-title">All lists</span>
                <span className="content-sub">2 open</span>
              </div>
              <div className="scroll">
                <div className="task-drag"><div className="task" data-open="">
                  <div className="pri-bar" /><span className="twisty-gap" />
                  <button className="check">✓</button>
                  <div className="task-body" role="button" tabIndex={0} aria-current="true">
                    <div className="task-title"><span className="list-dot" />Plan a trip</div>
                  </div>
                  <div className="task-actions"><button>+ sub</button><button className="danger">del</button></div>
                </div></div>
              </div>
              <div className="composer-foot"><div className="quickadd"><input className="input" /></div></div>
            </div>
            <PaneDivider id="tasks" controls="tasks-list-pane" onCommit={split.commit} label="Resize" />
            <div className="task-pane" tabIndex={-1}>
              <div className="task-pane-blank">
                <div className="view-drawing task-pane-drawing" aria-hidden="true">
                  <svg className="day-drawing" viewBox="0 0 100 125"><path className="dm-line" d="M10 10L90 110" /></svg>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

/** Mount the frame at a width and wait until it is measurable. */
async function frame(w: number, { folded = false } = {}) {
  await viewport(w, 900)
  host = document.createElement('div')
  document.body.appendChild(host)
  let ready = false
  root = createRoot(host)
  root.render(<Frame folded={folded} onReady={() => { ready = true }} />)
  for (let i = 0; i < 200 && !ready; i++) await new Promise((r) => setTimeout(r, 5))
  expect(ready, 'the frame mounted').toBe(true)
  await document.fonts.ready
  await new Promise(requestAnimationFrame)
  await new Promise(requestAnimationFrame)
  const q = (sel: string) => host!.querySelector<HTMLElement>(sel)!
  return {
    work: q('.work'), list: q('.content'), divider: q('.pane-divider'), pane: q('.task-pane'),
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
function inOrder({ work, list, divider, pane, main }: Awaited<ReturnType<typeof frame>>) {
  expect(work.scrollWidth, 'the split overflows').toBeLessThanOrEqual(work.clientWidth)
  const [l, d, p, m] = [box(list), box(divider), box(pane), box(main)]
  expect(l.right).toBeLessThanOrEqual(d.left + 0.5)
  expect(d.left).toBeLessThanOrEqual(p.left + 0.5)
  expect(p.right).toBeLessThanOrEqual(m.right + 0.5)
  expect(d.w).toBeCloseTo(8, 0)
}

describe('the Tasks split', () => {
  it('gives the list 560px by default, and the task pane the rest', async () => {
    const f = await frame(1440)
    expect(box(f.list).w).toBeCloseTo(560, 0)
    expect(Math.abs(box(f.pane).left - box(f.divider).right)).toBeLessThanOrEqual(0.5)
    expect(Math.abs(box(f.pane).right - box(f.main).right)).toBeLessThanOrEqual(0.5)
    inOrder(f)
  })

  it('follows a drag, and keeps the width', async () => {
    const f = await frame(1440)
    await drag(f.divider, 100)
    expect(box(f.list).w).toBeCloseTo(660, 0)
    expect(localStorage.getItem(splitKey('tasks'))).toBe('660')
    expect(f.divider).toHaveAttribute('aria-valuenow', '660')
    inOrder(f)
  })

  it('stops at 360px either side', async () => {
    const f = await frame(1440)
    expect(box(f.main).w, 'the column at 1440 with the sidebar open').toBeCloseTo(1204, 0)
    await drag(f.divider, -2000)
    expect(box(f.list).w).toBeCloseTo(360, 0)
    inOrder(f)
    await drag(f.divider, 4000)
    expect(box(f.list).w).toBeCloseTo(1204 - 8 - 360, 0)
    expect(box(f.pane).w).toBeCloseTo(360, 0)
    inOrder(f)
  })

  it.each([[1100, false], [1920, false], [1440, true], [1920, true]] as const)(
    'fits at %i (folded: %s), at the default and at either limit', async (w, folded) => {
      const f = await frame(w, { folded })
      inOrder(f)
      await drag(f.divider, -4000)
      inOrder(f)
      await drag(f.divider, 4000)
      inOrder(f)
    })

  it('reads the list at its own width, however wide it is', async () => {
    const f = await frame(1920, { folded: true })
    await drag(f.divider, 4000)
    expect(box(f.list).w, 'vacuity: the list is wider than the measure').toBeGreaterThan(1000)
    const gutter = parseFloat(getComputedStyle(f.list).getPropertyValue('--gutter'))
    const head = host!.querySelector('.content-head')!
    expect(parseFloat(getComputedStyle(head).paddingRight)).toBeCloseTo(gutter, 0)
    expect(parseFloat(getComputedStyle(host!.querySelector('.scroll')!).paddingRight)).toBeCloseTo(0, 0)
  })

  it('places the empty pane\'s drawing centred, a little above the middle (Field notes)', async () => {
    const f = await frame(1440)
    const drawing = host!.querySelector('.task-pane-drawing .day-drawing')!
    const d = box(drawing)
    const p = box(f.pane)
    expect(d.w).toBeCloseTo(192, 0)
    expect(d.h).toBeCloseTo(240, 0)
    expect(Math.abs((d.left + d.right) / 2 - (p.left + p.right) / 2)).toBeLessThanOrEqual(1)
    // The spacers split the room the drawing leaves 2:3, so its top is 40% of
    // the way down that room, and above the middle of the pane.
    expect((d.top - p.top) / (p.h - d.h)).toBeCloseTo(0.4, 2)
    expect((d.top - p.top) / p.h).toBeLessThanOrEqual(0.5)
  })

  it('takes the open row\'s tint from hover, under a preset too', async () => {
    applyDesign(document.documentElement, 'refined')
    await frame(1440)
    const row = host!.querySelector('.task')!
    const probe = document.createElement('span')
    probe.style.background = 'var(--row-hover)'
    host!.querySelector('.shell')!.appendChild(probe)
    expect(getComputedStyle(row).backgroundColor).toBe(getComputedStyle(probe).backgroundColor)
  })
})

// The pane's Save is `aria-disabled` rather than disabled while there is
// nothing to save (it stays in the tab order), and has to look it as a
// disabled button does, under either design.
describe('a Save that cannot be pressed', () => {
  it.each([['Field notes', null], ['a preset', 'refined']] as const)(
    'is dimmed as a disabled button is, under %s', async (_, preset) => {
      applyDesign(document.documentElement, preset)
      host = document.createElement('div')
      document.body.appendChild(host)
      root = createRoot(host)
      root.render(
        <div className="shell" data-layout="sidebar">
          <button className="btn" data-testid="plain">Save</button>
          <button className="btn" data-testid="disabled" disabled>Save</button>
          <button className="btn" data-testid="aria" aria-disabled="true">Save</button>
        </div>,
      )
      for (let i = 0; i < 200 && !host.querySelector('[data-testid="aria"]'); i++) {
        await new Promise((r) => setTimeout(r, 5))
      }
      const style = (id: string) => getComputedStyle(host!.querySelector(`[data-testid="${id}"]`)!)
      expect(style('disabled').opacity, 'vacuity: a disabled button is dimmed')
        .not.toBe(style('plain').opacity)
      expect(style('aria').opacity).toBe(style('disabled').opacity)
      expect(style('aria').cursor).toBe(style('disabled').cursor)
    })
})

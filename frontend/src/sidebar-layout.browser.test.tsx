// The sidebar layout's frame (layout.ts, styles/layout.css), measured in a real
// browser. `layout-shell.test.tsx` pins which tree mounts; this pins what the
// stylesheet does with it — which is the half jsdom cannot see.
//
// Raw markup in the shape AppNav, TabBar and the views render (see
// test/browser-measure.ts on why markup rather than components). The shapes
// are the real ones, down to the elements between the elements a rule names:
// the first version of this file wrote a Tasks row with the tick straight
// after the priority bar, which the real row never does (a twisty sits
// between them), and so passed a rule that matched no row in the app.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { applyDesign } from './appearance'
import { box, mount, viewport } from './test/browser-measure'

beforeEach(() => { document.body.innerHTML = '' })

const VIEWS_EN = ['Today', 'Home', 'Tasks', 'Calendar']
const VIEWS_DE = ['Heute', 'Start', 'Aufgaben', 'Kalender']

const tabs = (labels: string[], active: number) =>
  labels.map((v, i) => `<button class="tab ${i === active ? 'active' : ''}">${v}</button>`).join('')

/** The desktop frame as App renders it: the nav, the view's column, and — as
 *  the frame's own last child, not the nav's — the settings menu. */
const desk = ({ main = '', menu = '', slot = '', folded = false } = {}) => `
  <div class="shell" data-layout="sidebar"><div class="frame"${folded ? ' data-nav="folded"' : ''}>
    <nav class="appnav${folded ? ' collapsed' : ''}" aria-label="Views">
      <div class="appnav-head">${folded ? '' : '<span class="brand">Smylte<span class="dot">.</span></span>'}
        <button class="icon-btn appnav-fold">${folded ? '»' : '«'}</button></div>
      ${folded ? '' : `<div class="tabs appnav-tabs">${tabs(VIEWS_EN, 1)}</div>`}
      <div class="appnav-slot">${slot}</div>
      <div class="appnav-foot"><button class="appnav-settings"><svg width="15" height="15"></svg>
        ${folded ? '' : '<span class="appnav-settings-word">Settings</span>'}</button></div>
    </nav>
    <div class="frame-main">${main || `<div class="content">
      <div class="content-head"><span class="content-title">Home</span><span class="content-sub">5 modules</span></div>
    </div>`}</div>
    ${menu}
  </div></div>`

/** The phone frame: the view's column, the bar under it, and anything drawn
 *  beside the bar (the settings sheet, a toast). */
const phone = (labels: string[], { main = '', after = '' } = {}) => `
  <div class="shell" data-layout="sidebar"><div class="frame">
    <div class="frame-main">${main || '<div class="content"></div>'}</div>
    <nav class="tabbar" aria-label="Views">
      ${tabs(labels, 0)}
      <button class="icon-btn"><svg width="15" height="15"></svg></button>
    </nav>
    ${after}
  </div></div>`

/** A resolved colour, the way the browser computes the same token elsewhere. */
function tokenColor(host: HTMLElement, token: string): string {
  const probe = document.createElement('span')
  probe.style.color = `var(${token})`
  host.querySelector('.shell')!.appendChild(probe)
  const c = getComputedStyle(probe).color
  probe.remove()
  return c
}

describe('on a desktop', () => {
  it('is one column down the left, the full height, with the view beside it', async () => {
    await viewport(1280, 800)
    const host = await mount(desk())
    const nav = box(host.querySelector('.appnav')!)
    const main = box(host.querySelector('.frame-main')!)
    expect(nav.left).toBe(0)
    expect(nav.w).toBe(236)
    expect(nav.h).toBe(800)
    expect(main.left).toBe(nav.right)
    expect(main.right).toBe(1280)
    // Settings is at the foot, whatever the column above it holds.
    expect(box(host.querySelector('.appnav-settings')!).bottom).toBeGreaterThan(760)
  })

  it('marks the open view with a drawn coral underline under Field notes', async () => {
    // AppNav's own markup for two views (Marks.tsx's TabIcon and TabInk).
    const tab = (active: boolean, label: string) => `
      <button type="button" class="tab ${active ? 'active' : ''}">
        <svg class="tab-icon" viewBox="0 0 24 24"><path d="M4 4h16"/></svg>
        <span class="tab-label">${label}</span>
        <svg class="tab-ink" viewBox="0 0 34 6"><path class="ink" pathLength="1" d="M2 4C9 2.4 18 2 32 3.2"/></svg>
      </button>`
    await viewport(1280, 800)
    const host = await mount(`<div class="shell" data-layout="sidebar"><div class="frame">
      <nav class="appnav"><div class="appnav-tabs">${tab(true, 'Today')}${tab(false, 'Tasks')}</div></nav>
    </div></div>`)
    const [open, other] = [...host.querySelectorAll('.tab-ink path')].map((p) => getComputedStyle(p))
    expect(open.strokeDashoffset).toBe('0px')
    expect(open.stroke).toBe(tokenColor(host, '--accent'))
    expect(other.strokeDashoffset, 'only the open view is underlined').not.toBe('0px')
    expect(getComputedStyle(host.querySelector('.tab.active')!).backgroundColor).toBe('rgba(0, 0, 0, 0)')
  })

  it('draws the views as C3 rows: no rule, the open one filled with an accent bar (the refined preset)', async () => {
    applyDesign(document.documentElement, 'refined')
    await viewport(1280, 800)
    const host = await mount(desk())
    const [today, home] = host.querySelectorAll('.appnav .tab')
    const cs = getComputedStyle(today)
    expect(cs.borderBottomWidth, 'the strip underline is gone').toBe('0px')
    expect(box(today).h, 'under the 38px control floor (F4)').toBeGreaterThanOrEqual(38)
    expect(box(today).w, 'a row spans the column, less its inset').toBeGreaterThan(200)
    const on = getComputedStyle(home)
    expect(on.boxShadow).toMatch(/inset/)
    expect(on.backgroundColor).not.toBe(cs.backgroundColor)
  })

  it('drops the rule under a view header, which is the page\'s only one now', async () => {
    await viewport(1280, 800)
    const host = await mount(desk())
    const head = getComputedStyle(host.querySelector('.content-head')!)
    expect(head.borderBottomColor).toBe('rgba(0, 0, 0, 0)')
  })

  it('folds to a 52px rail, and the view takes the rest', async () => {
    await viewport(1280, 800)
    const host = await mount(desk({ folded: true }))
    expect(box(host.querySelector('.appnav')!).w).toBe(52)
    expect(box(host.querySelector('.frame-main')!).left).toBe(52)
  })
})

describe('the settings menu', () => {
  // As SettingsMenu draws it on a wide screen: inside its box-less wrapper.
  const MENU = '<div class="set-frame"><div class="menu settings-menu" data-view="panel" style="height: 400px"><button class="btn ghost">x</button></div></div>'

  it.each([false, true])('opens beside the column, inside the window (folded: %s)', async (folded) => {
    await viewport(1024, 768)
    const host = await mount(desk({ menu: MENU, folded }))
    const nav = box(host.querySelector('.appnav')!)
    const menu = box(host.querySelector('.menu')!)
    expect(menu.left).toBeGreaterThan(nav.right)
    expect(menu.left - nav.right, 'the menu is not beside the column').toBeLessThanOrEqual(12)
    expect(menu.right).toBeLessThanOrEqual(1024)
    expect(menu.bottom).toBeLessThanOrEqual(768)
    expect(menu.top).toBeGreaterThanOrEqual(0)
  })

  it('inherits none of the column\'s custom properties', async () => {
    // Drawn inside the nav it took the paper hover (--bg-elev, the menu's own
    // background, so no hover showed at all) and the inset focus offset.
    await viewport(1280, 800)
    const host = await mount(desk({ menu: MENU }))
    const menu = getComputedStyle(host.querySelector('.menu')!)
    const nav = getComputedStyle(host.querySelector('.appnav')!)
    const page = getComputedStyle(document.body)
    for (const prop of ['--ghost-hover-bg', '--focus-offset']) {
      expect(menu.getPropertyValue(prop), prop).toBe(page.getPropertyValue(prop))
    }
    expect(nav.getPropertyValue('--ghost-hover-bg'), 'vacuity: the column does set it')
      .not.toBe(page.getPropertyValue('--ghost-hover-bg'))
  })

  it('keeps the phone sheet\'s own icon buttons their size', async () => {
    // `.tabbar .icon-btn` once reached the sheet's Back and Close and made
    // them 44px, wider than the slot that stands in for Back. Under Field
    // notes they are the controls' own --control-h square (40px), with no
    // edge (fieldnotes.css, "controls"), and the slot is as wide as Back, so
    // the title stays centred; the bar's 44px must still not reach them.
    await viewport(390, 844)
    const host = await mount(phone(VIEWS_EN, { after: `
      <div class="overlay set-overlay"><div class="settings-menu set-sheet" data-view="panel">
        <div class="set-head"><button class="icon-btn set-back">‹</button>
          <span class="set-title">Appearance</span><button class="icon-btn set-close">✕</button></div>
      </div></div>` }))
    for (const sel of ['.set-back', '.set-close']) {
      const b = box(host.querySelector(sel)!)
      expect(b.w, sel).toBeCloseTo(40, 0)
      expect(b.h, sel).toBeCloseTo(40, 0)
    }
    expect(host.querySelector('.tabbar > .icon-btn')!.getBoundingClientRect().width,
      'vacuity: the bar\'s own gear is 44px').toBeCloseTo(44, 0)
  })

  it('and under a preset keeps them bordered and narrower than 40px', async () => {
    applyDesign(document.documentElement, 'refined')
    await viewport(390, 844)
    const host = await mount(phone(VIEWS_EN, { after: `
      <div class="overlay set-overlay"><div class="settings-menu set-sheet" data-view="panel">
        <div class="set-head"><button class="icon-btn set-back">‹</button>
          <span class="set-title">Appearance</span><button class="icon-btn set-close">✕</button></div>
      </div></div>` }))
    for (const sel of ['.set-back', '.set-close']) {
      const el = host.querySelector(sel)!
      expect(box(el).w, sel).toBeLessThan(40)
      expect(getComputedStyle(el).borderTopColor, sel).not.toBe('rgba(0, 0, 0, 0)')
    }
  })
})

describe('priority', () => {
  // The two row shapes TasksView draws, as it draws them: the list's TaskRow
  // puts a twisty (or its gap) between the bar and the tick; the day card
  // does not.
  const rows = `
    <div class="shell" data-layout="sidebar"><div class="scroll">
      <div class="task" data-pri="high" id="list-high"><div class="pri-bar pri-high"></div>
        <span class="twisty-gap"></span><button class="check">✓</button><div class="task-body">A</div></div>
      <div class="task" data-pri="med" id="list-parent"><div class="pri-bar pri-med"></div>
        <button class="twisty open">›</button><button class="check">✓</button><div class="task-body">B</div></div>
      <div class="task" id="list-none"><div class="pri-bar"></div>
        <span class="twisty-gap"></span><button class="check">✓</button><div class="task-body">C</div></div>
      <div class="day-card" data-pri="low" id="card-low"><div class="pri-bar pri-low"></div>
        <button class="check">✓</button><div class="day-card-body">D</div></div>
    </div></div>`

  it('is a 3px mark beside the title under Field notes, and the tick is left clear', async () => {
    await viewport(1280, 800)
    const host = await mount(rows)
    const bar = (id: string) => getComputedStyle(host.querySelector(`#${id} > .pri-bar`)!)
    expect(bar('list-high').backgroundColor).toBe(tokenColor(host, '--pri-high'))
    expect(bar('list-parent').backgroundColor).toBe(tokenColor(host, '--pri-med'))
    expect(bar('card-low').backgroundColor).toBe(tokenColor(host, '--pri-low'))
    for (const id of ['list-high', 'list-parent', 'card-low']) {
      expect(box(host.querySelector(`#${id} > .pri-bar`)!).w, id).toBe(3)
      expect(getComputedStyle(host.querySelector(`#${id} > .check`)!).borderTopColor, id).toBe('rgba(0, 0, 0, 0)')
    }
  })

  it('is the tick\'s edge on every row shape, and the bar is gone (the refined preset)', async () => {
    applyDesign(document.documentElement, 'refined')
    await viewport(1280, 800)
    const host = await mount(rows)
    const tick = (id: string) => getComputedStyle(host.querySelector(`#${id} > .check`)!).borderTopColor
    expect(tick('list-high')).toBe(tokenColor(host, '--pri-high'))
    expect(tick('list-parent')).toBe(tokenColor(host, '--pri-med'))
    expect(tick('card-low')).toBe(tokenColor(host, '--pri-low'))
    expect(tick('list-none')).toBe(tokenColor(host, '--mark-quiet'))
    for (const bar of host.querySelectorAll('.pri-bar')) {
      expect(getComputedStyle(bar).display).toBe('none')
    }
  })
})

describe('at a short window', () => {
  // A phone on its side gets the desktop frame (it is chosen by width), and
  // so does a short laptop window. The collections must keep some room.
  const lists = `<div class="side"><div class="side-head"><span class="label">Lists</span></div>
    <div class="side-list">${['Errands', 'Personal', 'Reading', 'Work', 'Home', 'Garden']
      .map((n) => `<div class="side-item"><span class="swatch"></span><span class="name">${n}</span></div>`).join('')}</div>
    <button class="side-completed">✓ View completed</button><button class="side-completed">⏸ View parked</button></div>`

  it.each([[844, 390], [932, 430]])('keeps the lists visible at %ix%i, and scrolls the column', async (w, h) => {
    await viewport(w, h)
    const host = await mount(desk({ slot: lists }))
    const list = host.querySelector('.side-list')!
    const row = box(list.querySelector('.side-item')!)
    expect(list.clientHeight, 'the lists got no room').toBeGreaterThanOrEqual(3 * row.h)
    const nav = host.querySelector('.appnav')!
    expect(getComputedStyle(nav).overflowY).toBe('auto')
    expect(nav.scrollHeight, 'vacuity: the column is taller than the window').toBeGreaterThan(nav.clientHeight)
    // …and Settings stays on screen at its foot while it does.
    const foot = box(host.querySelector('.appnav-settings')!)
    expect(foot.bottom).toBeLessThanOrEqual(h)
    expect(foot.bottom).toBeGreaterThan(h - 60)
  })
})

describe('Today', () => {
  // The header in its real shape: title, nav, figures, spacer, then the
  // actions group, with the ··· menu a child of that group.
  // Inside the wrapper TodayView always draws around the pane; two columns is
  // the owner's "centred".
  const pane = (cols: 'one' | 'two') => `
    <div class="work today-work">
    <div class="content today-pane"${cols === 'two' ? ' data-cols="two" data-wide="centred"' : ''}>
      <div class="content-head today-head">
        <span class="content-title">Today</span>
        <div class="today-nav"><button class="icon-btn">‹</button><button class="icon-btn">›</button></div>
        <span class="content-sub">Friday, September 25</span><span class="spacer"></span>
        <div class="today-acts">
          <button class="btn ghost today-review">Review</button>
          <button class="btn today-focus">Start working</button>
          <button class="btn ghost today-menu-btn mono">···</button>
          <div class="today-menu"><button class="today-menu-item">Shut down</button></div>
        </div>
      </div>
      <div class="scroll"></div>
    </div>
    </div>`

  it.each([[1280, 'one'], [1440, 'one'], [1920, 'one'], [1920, 'two']] as const)(
    'hangs the ··· menu from its button at %i (%s column)', async (w, cols) => {
      await viewport(w, 900)
      const host = await mount(desk({ main: pane(cols) }))
      const btn = box(host.querySelector('.today-menu-btn')!)
      const menu = box(host.querySelector('.today-menu')!)
      expect(Math.abs(menu.right - btn.right), 'the menu is not under its button').toBeLessThanOrEqual(1)
      expect(menu.top).toBeGreaterThanOrEqual(btn.bottom)
      expect(menu.top - btn.bottom).toBeLessThanOrEqual(10)
    })

  // Field notes' header, focus card and list head, in TodayView's order and as
  // direct children of the pane. The card and the list head are the two things
  // the measure missed: on a wide window they ran to the window's edge while the
  // header and the rows stopped at it.
  const notes = (cols: 'one' | 'two') => `
    <div class="work today-work">
    <div class="content today-pane"${cols === 'two' ? ' data-cols="two" data-wide="centred"' : ''}>
      <div class="content-head today-head fn-head">
        <div class="fn-date"><span class="fn-weekday">Friday</span><span class="fn-day">September 25</span></div>
        <div class="fn-drawing"></div>
      </div>
      <section class="focus-card" aria-label="Write the report">
        <button class="focus-card__title"><span class="focus-card__text">Write the report</span></button>
        <div class="focus-card__foot"><button class="btn focus-card__go">Start working</button></div>
      </section>
      <div class="fn-list-head">
        <div class="fn-head-text"><span class="content-title">Today</span><span class="content-sub today-count">1 of 3 done</span></div>
        <div class="fn-head-tools"><button class="today-linkish fn-plan">Plan my day</button></div>
      </div>
      <div class="scroll"><div class="today-cols"><div class="today-main">
        <ul class="today-list"><li class="today-row"><span class="today-title">Write the report</span></li></ul>
      </div></div></div>
    </div>
    </div>`
  const contentRight = (el: Element) => box(el).right - parseFloat(getComputedStyle(el).paddingRight)

  it.each([[2400, 'one'], [2400, 'two']] as const)(
    'holds the focus card and the list head to the measure at %i (%s column)', async (w, cols) => {
      await viewport(w, 900)
      const host = await mount(desk({ main: notes(cols) }))
      const pane = host.querySelector('.today-pane')!
      const gutter = parseFloat(getComputedStyle(pane).getPropertyValue('--gutter'))
      const head = contentRight(host.querySelector('.content-head')!)
      const scroll = host.querySelector('.scroll')!
      // A row keeps the gutter inside the scroll's content edge (--row-inset
      // comes out of its padding), so the rows' edge is that edge less the gutter.
      const rows = contentRight(scroll) - gutter
      const card = box(host.querySelector('.focus-card')!).right
      const listHead = contentRight(host.querySelector('.fn-list-head')!)
      expect(box(pane).right - head, 'vacuity: the header is held to a measure').toBeGreaterThan(300)
      expect(Math.abs(rows - head), 'the rows are not at the header\'s edge').toBeLessThanOrEqual(1)
      expect(Math.abs(card - head), 'the focus card runs past the measure').toBeLessThanOrEqual(1)
      expect(Math.abs(listHead - head), 'the list head runs past the measure').toBeLessThanOrEqual(1)
      if (cols === 'one') {
        expect(Math.abs(contentRight(host.querySelector('.today-row')!) - head), 'the row is not at the header\'s edge')
          .toBeLessThanOrEqual(1)
      }
    })

  it('leaves the focus card and the list head the width of the pane when the measure is wider than it', async () => {
    await viewport(1024, 900)
    const host = await mount(desk({ main: notes('one') }))
    const pane = box(host.querySelector('.today-pane')!)
    const gutter = parseFloat(getComputedStyle(host.querySelector('.today-pane')!).getPropertyValue('--gutter'))
    const card = box(host.querySelector('.focus-card')!)
    expect(Math.abs(card.left - (pane.left + gutter))).toBeLessThanOrEqual(1)
    expect(Math.abs(card.right - (pane.right - gutter))).toBeLessThanOrEqual(1)
    expect(parseFloat(getComputedStyle(host.querySelector('.fn-list-head')!).paddingRight)).toBeCloseTo(gutter, 0)
  })
})

describe('the toast', () => {
  const composer = `<div class="content"><div class="scroll" style="flex: 1"></div>
    <div class="composer-foot"><div class="quickadd"><input class="input" placeholder="Add a task…" />
      <button class="btn">New…</button></div></div></div>`
  const toast = '<div class="toast" role="alert"><span>Could not save</span><button class="icon-btn">✕</button></div>'

  it.each([[1280, 800], [1024, 768], [1920, 1080]])('clears the composer at %ix%i', async (w, h) => {
    await viewport(w, h)
    const host = await mount(desk({ main: composer, menu: toast }))
    const t = box(host.querySelector('.toast')!)
    const c = box(host.querySelector('.composer-foot > .quickadd')!)
    expect(t.bottom, 'the toast covers the composer').toBeLessThanOrEqual(c.top)
  })

  it('clears the composer and the tab bar on a phone', async () => {
    await viewport(390, 844)
    const host = await mount(phone(VIEWS_EN, { main: composer, after: toast }))
    const t = box(host.querySelector('.toast')!)
    expect(t.bottom).toBeLessThanOrEqual(box(host.querySelector('.composer-foot > .quickadd')!).top)
    expect(t.bottom).toBeLessThanOrEqual(box(host.querySelector('.tabbar')!).top)
  })
})

describe('on a phone', () => {
  it.each([
    [390, 'en', VIEWS_EN], [390, 'de', VIEWS_DE],
    [320, 'en', VIEWS_EN], [320, 'de', VIEWS_DE],
  ] as const)('fits every view along the bottom, untruncated, at %ipx (%s)', async (w, _, labels) => {
    await viewport(w, 844)
    const host = await mount(phone([...labels]))
    const bar = host.querySelector('.tabbar')!
    expect(box(bar).bottom).toBe(844)
    expect(bar.scrollWidth, 'the bar scrolls sideways').toBeLessThanOrEqual(bar.clientWidth)
    for (const tab of bar.querySelectorAll('.tab')) {
      expect(box(tab).h, `${tab.textContent} is under the 44px touch target`).toBeGreaterThanOrEqual(44)
      expect(tab.scrollWidth, `${tab.textContent} is cut off`).toBeLessThanOrEqual(tab.clientWidth)
    }
    const gear = box(bar.querySelector('.icon-btn')!)
    expect(gear.right).toBeLessThanOrEqual(w)
    expect(gear.h).toBeGreaterThanOrEqual(44)
  })

  it('marks the open view with the accent, not only a fill (the refined preset)', async () => {
    applyDesign(document.documentElement, 'refined')
    await viewport(390, 844)
    const host = await mount(phone(VIEWS_EN))
    const on = getComputedStyle(host.querySelector('.tabbar .tab.active')!)
    expect(on.boxShadow).toMatch(/inset/)
    expect(on.boxShadow).toContain(tokenColor(host, '--accent'))
  })

  it('stacks the view above the bar', async () => {
    await viewport(390, 844)
    const host = await mount(phone(VIEWS_EN))
    expect(box(host.querySelector('.frame-main')!).bottom).toBe(box(host.querySelector('.tabbar')!).top)
  })

  it('keeps the calendar\'s day rows the width of the list', async () => {
    // On the phone these rows are buttons, and a button's `width: auto` is
    // its text's — "Standup" drew 156px wide in a 390px list.
    await viewport(390, 844)
    const host = await mount(phone(VIEWS_EN, { main: `<div class="day-agenda">
      <button class="agenda-ev"><span class="t">9:30 AM</span><span>Standup</span></button>
      <button class="agenda-ev agenda-task"><span class="t">All day</span><span class="tick">○</span><span>Pay rent</span></button>
    </div>` }))
    const list = box(host.querySelector('.day-agenda')!)
    const inset = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--row-inset'))
    for (const row of host.querySelectorAll('.agenda-ev')) {
      expect(box(row).w, row.textContent!).toBeCloseTo(list.w - 2 * inset, 0)
    }
  })
})

describe('the composer', () => {
  it('is a floating box whose field has no edge of its own', async () => {
    await viewport(1280, 800)
    const host = await mount(`
      <div class="shell" data-layout="sidebar"><div class="content">
        <div class="composer-foot"><div class="quickadd">
          <input class="input" placeholder="Add a task…" /><button class="btn">New…</button>
        </div></div>
      </div></div>`)
    const boxEl = getComputedStyle(host.querySelector('.composer-foot > .quickadd')!)
    const field = getComputedStyle(host.querySelector('.composer-foot .input')!)
    expect(boxEl.borderTopLeftRadius).toBe('22px')      // --r-lg, Field notes' 22
    expect(boxEl.boxShadow).not.toBe('none')
    expect(field.borderTopColor).toBe('rgba(0, 0, 0, 0)')
    expect(getComputedStyle(host.querySelector('.composer-foot .btn')!).borderTopLeftRadius).toBe('12px')
  })
})

describe('Classic is not touched', () => {
  // The frame's sheet loads for every account. Everything in it is scoped to
  // the sidebar layout, and these are the rules most likely to leak if one
  // ever is not: the ones that restyle something Classic draws too. The row is
  // TaskRow's real shape, priority attribute and all.
  const classic = `
    <div class="shell" data-layout="classic"><div class="work"><div class="content" data-pane="list">
      <div class="content-head"><span class="content-title">All lists</span></div>
      <div class="scroll"><div class="task" data-pri="high"><div class="pri-bar pri-high"></div>
        <span class="twisty-gap"></span><button class="check">✓</button><div class="task-body">A</div></div></div>
    </div></div></div>`

  it('keeps the header rule and the priority bar', async () => {
    await viewport(1280, 800)
    const host = await mount(classic)
    expect(getComputedStyle(host.querySelector('.content-head')!).borderBottomWidth).toBe('1px')
    expect(getComputedStyle(host.querySelector('.content-head')!).borderBottomColor).not.toBe('rgba(0, 0, 0, 0)')
    expect(getComputedStyle(host.querySelector('.pri-bar')!).display).not.toBe('none')
    expect(box(host.querySelector('.pri-bar')!).w).toBe(3)
    // Field notes draws the tick's frame, so the box's own border is clear.
    expect(getComputedStyle(host.querySelector('.check')!).borderTopColor).toBe('rgba(0, 0, 0, 0)')
  })

  it('keeps its title size and full-width rows', async () => {
    await viewport(1440, 900)
    const host = await mount(classic)
    expect(getComputedStyle(host.querySelector('.content-title')!).fontSize).toBe('24px')
    expect(getComputedStyle(host.querySelector('.scroll')!).paddingRight).toBe('0px')
  })
})

// SettingsMenu keeps one tree at both widths, so on a wide screen the menu sits
// in a `.set-frame` wrapper, and in the Classic frame that wrapper is a child of
// `.topbar`, a flex row with a 22px gap. `display: contents` keeps it out of
// the row. Without it the wrapper is a zero-width flex item, and the gear moved
// 22px left every time Settings opened.
describe('the settings menu in the classic top bar', () => {
  const bar = (menu = '') => `<div class="shell"><div class="topbar">
    <span class="brand">Smylte<span class="dot">.</span></span>
    <div class="tabs"><button class="tab active">Today</button><button class="tab">Home</button></div>
    <span class="spacer"></span>
    <button class="icon-btn gear"><svg width="15" height="15"></svg></button>${menu}
  </div></div>`

  it('opens without moving the gear', async () => {
    await viewport(1280, 800)
    const closed = box((await mount(bar())).querySelector('.gear')!)
    document.body.innerHTML = ''
    const host = await mount(bar(
      '<div class="set-frame"><div class="menu settings-menu" data-view="panel"><button class="btn ghost">x</button></div></div>'))
    expect(getComputedStyle(host.querySelector('.set-frame')!).display).toBe('contents')
    expect(box(host.querySelector('.gear')!)).toEqual(closed)
  })
})

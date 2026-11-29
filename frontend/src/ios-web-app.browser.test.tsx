// The iOS Home Screen status strip, measured in a real browser.
//
// The strip is a stylesheet rule (styles/app.css) keyed on the attribute
// `ios-web-app.ts` sets, so the attribute is set here by hand and the browser is
// asked what it draws: the strip's box and colour, where the shell starts, and
// what is at the very top centre, which is the point WebKit hit-tests. Fixture
// markup follows `App.tsx`: the strip, then the shell and its frame. That the
// strip is rendered only beside the shell is pinned in layout-shell.test.tsx.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { box, mount, viewport } from './test/browser-measure'

beforeEach(() => {
  document.body.innerHTML = ''
  document.documentElement.dataset.surface = 'app'
})

afterEach(() => {
  delete document.documentElement.dataset.iosWebApp
  delete document.documentElement.dataset.theme
})

const SHELL = `
  <div class="status-strip" aria-hidden="true"></div>
  <div class="shell" data-layout="sidebar">
    <div class="frame">
      <div class="frame-main"><div class="today-pane"><div class="today-head fn-head">Sunday</div></div></div>
      <nav class="tabbar"><button class="tab">Today</button></nav>
    </div>
  </div>`

/** The strip and the shell, as App.tsx renders them, and the elements. */
async function page() {
  const host = await mount(SHELL)
  return {
    host,
    strip: host.querySelector('.status-strip')!,
    shell: host.querySelector('.shell')!,
    frame: host.querySelector('.frame')!,
  }
}

/** A computed colour as [r, g, b, a], from `rgb(…)` or `rgba(…)`. */
function rgba(css: string): number[] {
  const m = css.match(/^rgba?\(([^)]+)\)$/)
  expect(m, `not an rgb colour: ${css}`).not.toBeNull()
  const [r, g, b, a = 1] = m![1].split(/[ ,/]+/).filter(Boolean).map(Number)
  return [r, g, b, a]
}

describe('the status strip', () => {
  it('is not there outside an iOS Home Screen web app', async () => {
    await viewport(390)
    const { strip, shell } = await page()
    expect(getComputedStyle(strip).display).toBe('none')
    expect(getComputedStyle(shell).paddingTop).toBe('0px')
  })

  it('is a 12px strip across the top, in the page colour, with the shell below it', async () => {
    await viewport(390)
    document.documentElement.dataset.iosWebApp = ''
    const { strip, shell, frame } = await page()
    const s = getComputedStyle(strip)
    expect(s.position).toBe('fixed')
    expect(box(strip).top).toBe(0)
    expect(box(strip).left).toBe(0)
    expect(box(strip).w).toBe(window.innerWidth)
    expect(box(strip).h).toBe(12)
    const colour = rgba(s.backgroundColor)
    expect(colour[3], 'the strip is opaque').toBe(1)
    expect(s.backgroundColor).toBe(getComputedStyle(document.body).backgroundColor)
    expect(['none', '']).toContain(s.backdropFilter)
    expect(getComputedStyle(shell).paddingTop).toBe('12px')
    expect(box(frame).top).toBe(12)
    expect(document.elementFromPoint(window.innerWidth / 2, 4)).toBe(strip)
  })

  it('follows the page colour in the dark theme', async () => {
    await viewport(390)
    document.documentElement.dataset.iosWebApp = ''
    const { strip } = await page()
    const light = getComputedStyle(strip).backgroundColor
    document.documentElement.dataset.theme = 'dark'
    const dark = getComputedStyle(strip).backgroundColor
    expect(dark).toBe(getComputedStyle(document.body).backgroundColor)
    expect(dark).not.toBe(light)
  })

  it('is covered by a dialog scrim', async () => {
    await viewport(390)
    document.documentElement.dataset.iosWebApp = ''
    const { host, strip } = await page()
    host.querySelector('.frame-main')!.insertAdjacentHTML(
      'beforeend', '<div class="overlay"><div class="modal"><button>Ok</button></div></div>')
    const overlay = host.querySelector('.overlay')!
    const hit = document.elementFromPoint(window.innerWidth / 2, 4)
    expect(hit).not.toBe(strip)
    expect(overlay.contains(hit), 'the scrim covers the strip').toBe(true)
  })
})

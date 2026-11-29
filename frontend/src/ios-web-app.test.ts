import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { isIosWebApp, markIosWebApp } from './ios-web-app'

// Fake windows: plain objects with only what the module reads.
type Facts = {
  standalone?: boolean
  displayMode?: boolean
  iosCss?: boolean
  noMatchMedia?: boolean
  noCss?: boolean
}
function fakeWindow(f: Facts, doc?: unknown): Window {
  return {
    navigator: { standalone: f.standalone },
    matchMedia: f.noMatchMedia ? undefined : () => ({ matches: f.displayMode === true }),
    CSS: f.noCss ? undefined : { supports: (prop: string) => f.iosCss === true && prop === '-webkit-touch-callout' },
    document: doc,
  } as unknown as Window
}

describe('isIosWebApp', () => {
  it('is true for an iOS Home Screen app that says so through navigator.standalone', () => {
    expect(isIosWebApp(fakeWindow({ standalone: true, iosCss: true }))).toBe(true)
  })

  it('is true for an iOS app that says so through display-mode alone', () => {
    expect(isIosWebApp(fakeWindow({ displayMode: true, iosCss: true }))).toBe(true)
  })

  it('is false in an iOS Safari tab', () => {
    expect(isIosWebApp(fakeWindow({ standalone: false, displayMode: false, iosCss: true }))).toBe(false)
  })

  it('is false for an installed PWA on Android or the desktop', () => {
    expect(isIosWebApp(fakeWindow({ displayMode: true, iosCss: false }))).toBe(false)
  })

  it('is false, and does not throw, with no matchMedia and no CSS', () => {
    const win = fakeWindow({ noMatchMedia: true, noCss: true })
    expect(() => isIosWebApp(win)).not.toThrow()
    expect(isIosWebApp(win)).toBe(false)
    const standalone = fakeWindow({ standalone: true, noMatchMedia: true, noCss: true })
    expect(() => isIosWebApp(standalone)).not.toThrow()
    expect(isIosWebApp(standalone)).toBe(false)
  })
})

describe('markIosWebApp', () => {
  it('sets data-ios-web-app on the root element when it is an iOS web app', () => {
    const html = document.createElement('html')
    markIosWebApp(fakeWindow({ standalone: true, iosCss: true }, { documentElement: html }))
    expect(html.dataset.iosWebApp).toBe('')
    expect(html.hasAttribute('data-ios-web-app')).toBe(true)
  })

  it('leaves the root element untouched when it is not', () => {
    const html = document.createElement('html')
    markIosWebApp(fakeWindow({ standalone: false, iosCss: true }, { documentElement: html }))
    expect(html.hasAttribute('data-ios-web-app')).toBe(false)
  })

  it('never removes an existing attribute', () => {
    const html = document.createElement('html')
    html.dataset.iosWebApp = ''
    markIosWebApp(fakeWindow({ standalone: false }, { documentElement: html }))
    expect(html.hasAttribute('data-ios-web-app')).toBe(true)
  })
})

describe('ios web app: main.tsx', () => {
  // The one call that turns the strip on. Taken out, or moved after the first
  // render, every suite would stay green while iOS users got the blur back.
  it('marks the document before anything renders', () => {
    const src = readFileSync(resolve(process.cwd(), 'src/main.tsx'), 'utf8')
      .replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|\s)\/\/.*$/gm, '$1')
    const mark = src.indexOf('markIosWebApp()')
    expect(mark).toBeGreaterThan(-1)
    expect(mark).toBeLessThan(src.indexOf('createRoot('))
  })
})

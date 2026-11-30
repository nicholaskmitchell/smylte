import { beforeEach, describe, expect, it } from 'vitest'
import {
  DEFAULT_LAYOUT, DEFAULT_TODAY_WIDE, LAYOUTS, TODAY_WIDE_KEY, cacheTodayWide, isTodayWide,
  nextTodayWide, readCachedTodayWide, todayWideKey, LAYOUT_KEY, SIDEBAR_COLLAPSED_KEY, cacheLayout,
  cacheSidebarCollapsed, isLayout, layoutKey, nextLayout, readCachedLayout,
  readCachedSidebarCollapsed,
} from './layout'
import { translate } from './i18n/index'

describe('the shipped frames', () => {
  it('opens on the sidebar', () => {
    // An account that never chose has no `layout` key at all, and that absence
    // is the refinement's frame. Classic is kept, not defaulted to.
    expect(DEFAULT_LAYOUT).toBe('sidebar')
  })

  it('knows exactly the two frames the backend accepts', () => {
    // SettingsPatch.layout is Literal["sidebar", "classic"]; a third token here
    // would be a 422 that loses the whole settings write.
    expect([...LAYOUTS].sort()).toEqual(['classic', 'sidebar'])
    for (const l of LAYOUTS) expect(isLayout(l)).toBe(true)
  })

  it('refuses anything else off the wire', () => {
    for (const v of ['', 'tabs', 'Sidebar', null, undefined, 0, {}, ['sidebar']]) {
      expect(isLayout(v)).toBe(false)
    }
  })

  it('cycles between the two', () => {
    expect(nextLayout('sidebar')).toBe('classic')
    expect(nextLayout('classic')).toBe('sidebar')
  })

  it('names each frame in both catalogues', () => {
    // `layoutKey` hands back a key; an entry missing from a catalogue renders
    // as the key itself, which is the thing this pins.
    for (const lang of ['en', 'de'] as const) {
      for (const l of LAYOUTS) {
        const name = translate(lang, layoutKey(l))
        expect(name).not.toBe(layoutKey(l))
        expect(name.length).toBeGreaterThan(0)
      }
    }
    expect(translate('en', layoutKey('sidebar'))).toBe('Sidebar')
    expect(translate('en', layoutKey('classic'))).toBe('Classic')
  })
})

describe('the boot cache', () => {
  beforeEach(() => localStorage.clear())

  it('is empty until something is stored', () => {
    expect(readCachedLayout()).toBeNull()
  })

  it('round-trips both frames', () => {
    cacheLayout('classic')
    expect(readCachedLayout()).toBe('classic')
    cacheLayout('sidebar')
    expect(readCachedLayout()).toBe('sidebar')
  })

  it('ignores a value it did not write', () => {
    // localStorage is writable by anything with script on this origin, and the
    // value decides which tree the shell mounts.
    localStorage.setItem(LAYOUT_KEY, 'masthead')
    expect(readCachedLayout()).toBeNull()
  })
})

describe('the fold\'s boot cache', () => {
  beforeEach(() => localStorage.clear())

  it('is empty until something is stored', () => {
    expect(readCachedSidebarCollapsed()).toBeNull()
  })

  it('round-trips both states', () => {
    cacheSidebarCollapsed(true)
    expect(readCachedSidebarCollapsed()).toBe(true)
    cacheSidebarCollapsed(false)
    expect(readCachedSidebarCollapsed()).toBe(false)
  })

  it('ignores a value it did not write', () => {
    localStorage.setItem(SIDEBAR_COLLAPSED_KEY, 'true')
    expect(readCachedSidebarCollapsed()).toBeNull()
  })
})

describe('how Today uses a wide window', () => {
  beforeEach(() => localStorage.clear())

  it('opens on the split', () => {
    // An account that never chose has no `today_wide` key at all.
    expect(DEFAULT_TODAY_WIDE).toBe('split')
  })

  it('knows exactly the two values the backend accepts', () => {
    // SettingsPatch.today_wide is Literal["split", "centred"].
    for (const v of ['split', 'centred']) expect(isTodayWide(v)).toBe(true)
    for (const v of ['', 'left', 'Split', null, undefined, 0, {}, ['split']]) {
      expect(isTodayWide(v)).toBe(false)
    }
  })

  it('cycles between the two', () => {
    expect(nextTodayWide('split')).toBe('centred')
    expect(nextTodayWide('centred')).toBe('split')
  })

  it('names each value in both catalogues', () => {
    for (const lang of ['en', 'de'] as const) {
      for (const w of ['split', 'centred'] as const) {
        const name = translate(lang, todayWideKey(w))
        expect(name).not.toBe(todayWideKey(w))
        expect(name.length).toBeGreaterThan(0)
      }
    }
  })

  it('round-trips both values through the boot cache', () => {
    expect(readCachedTodayWide()).toBeNull()
    cacheTodayWide('centred')
    expect(readCachedTodayWide()).toBe('centred')
    cacheTodayWide('split')
    expect(readCachedTodayWide()).toBe('split')
  })

  it('ignores a cached value it did not write', () => {
    localStorage.setItem(TODAY_WIDE_KEY, 'left')
    expect(readCachedTodayWide()).toBeNull()
  })
})

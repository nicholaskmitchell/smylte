// The divider's stylesheet, read as text (see mobile-layout.test.ts for why).
// design-tokens.test.ts already holds every layout.css selector to the sidebar
// prefix; this pins the divider's own numbers and that its selectors keep it.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const css = readFileSync(resolve(process.cwd(), 'src/styles/layout.css'), 'utf8')
  .replace(/\/\*[\s\S]*?\*\//g, '')

describe('the pane divider stylesheet', () => {
  it('is 8px wide', () => {
    expect(css).toMatch(/\.shell\[data-layout="sidebar"\]\s*\{\s*--divider-w:\s*8px;\s*\}/)
  })

  it('grows its hit area on a coarse pointer, to 44px', () => {
    expect(css).toMatch(
      /@media \(pointer: coarse\)\s*\{\s*\.shell\[data-layout="sidebar"\] \.pane-divider::after\s*\{[^}]*inset:\s*0 -18px/)
  })

  it('keeps every divider selector under the sidebar layout', () => {
    const selectors = [...css.matchAll(/([^{}]*\.(?:pane-divider|work\[data-dragging\])[^{}]*)\{/g)]
      .flatMap((m) => m[1].split(',').map((s) => s.trim()))
      .filter((s) => /pane-divider|data-dragging/.test(s))
    expect(selectors.length).toBeGreaterThan(0)
    for (const sel of selectors) {
      expect(sel, sel).toMatch(/^\.shell\[data-layout="sidebar"\] /)
    }
  })

  it('uses the ghost edge, which every design declares, and not --rule-strong', () => {
    const body = css.slice(css.indexOf('.pane-divider {'))
    expect(body).toContain('var(--ghost-hover-edge)')
    expect(body).not.toContain('--rule-strong')
  })

  it('puts the hover line in a hover media query, and focus and drag outside it', () => {
    expect(css).toMatch(/@media \(hover: hover\)\s*\{\s*\.shell\[data-layout="sidebar"\] \.pane-divider:hover::before/)
    expect(css).toMatch(/\.pane-divider:focus-visible::before,\s*\.shell\[data-layout="sidebar"\] \.work\[data-dragging\] > \.pane-divider::before/)
  })

  it('stops selection on the dragged container, never on `*`', () => {
    expect(css).toMatch(
      /\.shell\[data-layout="sidebar"\] \.work\[data-dragging\]\s*\{[^}]*user-select:\s*none/)
  })
})

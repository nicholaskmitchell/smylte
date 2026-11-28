import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { seedOf, wave } from './components/Marks'

// The desk unit's renderer (backend/smylted/display/marks.py) ports seedOf and
// wave() to Python, so the panel's checks and strikes are drawn by the same hand
// as the app's. backend/smylted/display/marks.json carries vectors the Python
// port produces; the backend's own test holds the port to them, and this holds
// the app's functions to the same vectors. A change to either side's arithmetic
// fails one of the two.
type Vectors = {
  seed_of: { text: string; seed: number }[]
  wave: { line: { x: number; y: number; w: number; h: number }; seed: number; d: string }[]
}
const marks = JSON.parse(
  readFileSync(resolve(process.cwd(), '../backend/smylted/display/marks.json'), 'utf8'),
) as { vectors: Vectors }

describe('the desk marks share the app’s seedOf and wave', () => {
  it('seedOf gives every vector’s seed', () => {
    expect(marks.vectors.seed_of.length).toBeGreaterThan(0)
    for (const v of marks.vectors.seed_of) expect(seedOf(v.text)).toBe(v.seed)
  })

  it('wave draws every vector’s path, character for character', () => {
    expect(marks.vectors.wave.length).toBeGreaterThan(0)
    for (const v of marks.vectors.wave) expect(wave(v.line, v.seed)).toBe(v.d)
  })
})

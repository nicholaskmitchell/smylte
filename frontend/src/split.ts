// Split panes: a window wide enough to show a list beside what it opens.
//
// The width of the left pane is a property of the device, not the person: a
// laptop and a wide monitor want different splits. So it lives in localStorage
// beside the other per-device choices, never in the account's settings.

import { useCallback, useState, type CSSProperties } from 'react'

/** The window width where a pane splits. */
export const SPLIT_MIN = 1100

export type SplitId = 'tasks' | 'today'

/** Narrowest left pane, and the room the right pane keeps. */
export const SPLITS: Record<SplitId, { min: number; rightMin: number }> = {
  tasks: { min: 360, rightMin: 360 },
  today: { min: 480, rightMin: 280 },
}

/** An arrow key moves the divider this far; Shift moves it four times as far. */
export const SPLIT_STEP = 16

export function splitKey(id: SplitId): string {
  return 'smylte-split-' + id
}

/** The saved width in whole pixels, or null when there is none worth using. */
export function readSplit(id: SplitId): number | null {
  try {
    const raw = localStorage.getItem(splitKey(id))
    if (raw === null) return null
    const n = Number(raw)
    return Number.isFinite(n) && n > 0 ? Math.round(n) : null
  } catch {
    return null
  }
}

export function writeSplit(id: SplitId, px: number): void {
  try {
    localStorage.setItem(splitKey(id), String(Math.round(px)))
  } catch { /* private mode or a full disk: the width just won't be kept */ }
}

export function clearSplit(id: SplitId): void {
  try {
    localStorage.removeItem(splitKey(id))
  } catch { /* nothing to clear */ }
}

/**
 * The saved width of a split. `style` goes on the container that holds both
 * panes: the stylesheet reads `--split-w` and clamps it, so a width saved on a
 * bigger window never overflows a smaller one.
 */
export function useSplit(id: SplitId): {
  width: number | null
  commit: (px: number | null) => void
  style: CSSProperties
} {
  const [width, setWidth] = useState<number | null>(() => readSplit(id))
  const commit = useCallback((px: number | null) => {
    if (px === null) {
      clearSplit(id)
      setWidth(null)
    } else {
      writeSplit(id, px)
      setWidth(Math.round(px))
    }
  }, [id])
  const style = (width !== null ? { '--split-w': `${width}px` } : {}) as CSSProperties
  return { width, commit, style }
}

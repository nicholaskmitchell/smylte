import { useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { SPLIT_STEP, SPLITS, type SplitId } from '../split'

type Measure = { now: number; max: number }

/**
 * The draggable edge between two panes. It sits between them in a flex
 * container, so the pane before it is the one it sizes and the container is its
 * parent; both are read when something happens rather than passed in.
 *
 * A drag writes `--split-w` straight onto the container and the ARIA value
 * onto itself: a React render per pointer move would re-render the whole view
 * to move one edge. The width is handed to `onCommit` once, when the pointer
 * lets go.
 */
export function PaneDivider({ id, controls, onCommit, label }: {
  id: SplitId
  /** The id of the left pane element. */
  controls: string
  /** The new width in pixels, or null for the default. */
  onCommit: (px: number | null) => void
  /** The accessible name. */
  label: string
}) {
  const ref = useRef<HTMLDivElement>(null)
  const { min, rightMin } = SPLITS[id]
  const [m, setM] = useState<Measure>({ now: min, max: min })
  const drag = useRef<{
    startX: number; startW: number; last: number; moved: boolean; box: HTMLElement | null
  } | null>(null)

  /** The left pane's rendered width and the widest it may be, from the DOM as it is. */
  function measure(): Measure {
    const el = ref.current
    const left = el?.previousElementSibling
    const box = el?.parentElement
    if (!el || !left || !box) return { now: min, max: min }
    const now = Math.round(left.getBoundingClientRect().width)
    const max = Math.max(min, Math.round(box.getBoundingClientRect().width - el.offsetWidth - rightMin))
    return { now, max }
  }

  // The values follow the panes as the window resizes, in this component's own
  // state so that only the divider renders.
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const sync = () => {
      if (drag.current) return
      const next = measure()
      setM((p) => (p.now === next.now && p.max === next.max ? p : next))
    }
    sync()
    // Absent on a browser without one; `new ResizeObserver` would throw here.
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(sync)
    if (el.previousElementSibling) ro.observe(el.previousElementSibling)
    if (el.parentElement) ro.observe(el.parentElement)
    return () => ro.disconnect()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id])

  // Removed mid-drag (the window narrowed under the pointer, the pane changed),
  // the capture is never lost here, so the drag's marks are taken off the
  // container now: `data-dragging` would keep its text unselectable, and the
  // hand-set width would outlast the drag. Taking the width off is safe because
  // the divider and the container's split style always toggle together: a
  // divider that unmounts means the split is off, so the container's
  // `--split-w` is gone with it.
  useLayoutEffect(() => () => {
    const d = drag.current
    if (!d) return
    drag.current = null
    d.box?.removeAttribute('data-dragging')
    if (d.moved) d.box?.style.removeProperty('--split-w')
  }, [])

  const clamp = (px: number, max: number) => Math.min(max, Math.max(min, px))

  function onPointerDown(e: PointerEvent<HTMLDivElement>) {
    if (e.button !== 0 || !e.isPrimary) return
    const el = e.currentTarget
    el.setPointerCapture(e.pointerId)
    const { now } = measure()
    drag.current = { startX: e.clientX, startW: now, last: now, moved: false, box: el.parentElement }
    el.parentElement?.setAttribute('data-dragging', '')
    e.preventDefault()
  }

  function onPointerMove(e: PointerEvent<HTMLDivElement>) {
    const d = drag.current
    if (!d) return
    const { max } = measure()
    const next = clamp(d.startW + (e.clientX - d.startX), max)
    d.last = next
    d.moved = true
    e.currentTarget.parentElement?.style.setProperty('--split-w', next + 'px')
    e.currentTarget.setAttribute('aria-valuenow', String(next))
  }

  // Up, cancel and the divider leaving the page all end in this.
  function onLostCapture(e: PointerEvent<HTMLDivElement>) {
    const d = drag.current
    if (!d) return
    drag.current = null
    e.currentTarget.parentElement?.removeAttribute('data-dragging')
    // The observer skipped the moves, and no later resize may come to say so.
    setM(measure())
    if (d.moved) onCommit(d.last)
  }

  function onKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    const { now, max } = measure()
    const step = SPLIT_STEP * (e.shiftKey ? 4 : 1)
    let next: number | null | undefined
    if (e.key === 'ArrowLeft') next = clamp(now - step, max)
    else if (e.key === 'ArrowRight') next = clamp(now + step, max)
    else if (e.key === 'Home') next = min
    else if (e.key === 'End') next = max
    else if (e.key === 'Enter') next = null
    if (next === undefined) return
    e.preventDefault()
    onCommit(next)
  }

  return (
    <div ref={ref} className="pane-divider" role="separator" aria-orientation="vertical"
      tabIndex={0} aria-controls={controls} aria-label={label}
      aria-valuemin={min} aria-valuemax={m.max} aria-valuenow={m.now}
      onPointerDown={onPointerDown} onPointerMove={onPointerMove}
      onLostPointerCapture={onLostCapture} onKeyDown={onKeyDown}
      onDoubleClick={() => onCommit(null)} />
  )
}

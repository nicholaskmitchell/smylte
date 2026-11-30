import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render } from '@testing-library/react'
import { PaneDivider } from './PaneDivider'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

const rect = (width: number) => ({
  width, height: 600, top: 0, left: 0, right: width, bottom: 600, x: 0, y: 0, toJSON: () => ({}),
}) as DOMRect

/** A container 1200 wide holding a left pane 500 wide, the divider (8 wide) and a right pane. */
function setup(onCommit = vi.fn(), leftWidth = 500) {
  // Before the render: the divider measures once as it mounts.
  const real = Element.prototype.getBoundingClientRect
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    const id = this.getAttribute('data-testid')
    return id === 'box' ? rect(1200) : id === 'left' ? rect(leftWidth) : real.call(this)
  })
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(8)
  const view = render(
    <div data-testid="box">
      <div id="left" data-testid="left">left</div>
      <PaneDivider id="tasks" controls="left" onCommit={onCommit} label="Resize" />
      <div>right</div>
    </div>,
  )
  const box = view.getByTestId('box')
  const sep = view.getByRole('separator')
  sep.setPointerCapture = vi.fn()
  return { box, sep, onCommit }
}

describe('PaneDivider', () => {
  it('is a vertical separator that names the pane it controls', () => {
    const { sep } = setup()
    expect(sep).toHaveAttribute('aria-orientation', 'vertical')
    expect(sep).toHaveAttribute('aria-controls', 'left')
    expect(sep).toHaveAttribute('aria-label', 'Resize')
    expect(sep).toHaveAttribute('tabindex', '0')
    expect(sep).toHaveAttribute('aria-valuemin', '360')
    expect(sep.textContent).toBe('')
  })

  it('moves by a step with the arrows, and by four with Shift', () => {
    const { sep, onCommit } = setup()
    fireEvent.keyDown(sep, { key: 'ArrowRight' })
    expect(onCommit).toHaveBeenLastCalledWith(516)
    fireEvent.keyDown(sep, { key: 'ArrowRight', shiftKey: true })
    expect(onCommit).toHaveBeenLastCalledWith(564)
    fireEvent.keyDown(sep, { key: 'ArrowLeft' })
    expect(onCommit).toHaveBeenLastCalledWith(484)
  })

  it('goes to the ends with Home and End', () => {
    const { sep, onCommit } = setup()
    fireEvent.keyDown(sep, { key: 'Home' })
    expect(onCommit).toHaveBeenLastCalledWith(360)
    fireEvent.keyDown(sep, { key: 'End' })
    expect(onCommit).toHaveBeenLastCalledWith(1200 - 8 - 360)
  })

  it('clamps an arrow at the ends', () => {
    const near = setup(vi.fn(), 370)
    fireEvent.keyDown(near.sep, { key: 'ArrowLeft', shiftKey: true })
    expect(near.onCommit).toHaveBeenLastCalledWith(360)
    cleanup()
    vi.restoreAllMocks()
    const far = setup(vi.fn(), 820)
    fireEvent.keyDown(far.sep, { key: 'ArrowRight' })
    expect(far.onCommit).toHaveBeenLastCalledWith(832)
  })

  it('goes back to the default on Enter and on a double click', () => {
    const { sep, onCommit } = setup()
    fireEvent.keyDown(sep, { key: 'Enter' })
    expect(onCommit).toHaveBeenLastCalledWith(null)
    onCommit.mockClear()
    fireEvent.doubleClick(sep)
    expect(onCommit).toHaveBeenCalledTimes(1)
    expect(onCommit).toHaveBeenLastCalledWith(null)
  })

  it('leaves other keys alone', () => {
    const { sep, onCommit } = setup()
    const ok = fireEvent.keyDown(sep, { key: 'a' })
    expect(ok).toBe(true)
    expect(onCommit).not.toHaveBeenCalled()
  })

  it('reports the rendered width and the room to grow in its ARIA values', () => {
    const { sep } = setup()
    expect(sep).toHaveAttribute('aria-valuenow', '500')
    expect(sep).toHaveAttribute('aria-valuemax', '832')
  })

  it('drags: writes --split-w while moving and commits once at the end', () => {
    const { box, sep, onCommit } = setup()
    fireEvent.pointerDown(sep, { button: 0, isPrimary: true, pointerId: 1, clientX: 500 })
    expect(box).toHaveAttribute('data-dragging')
    expect(sep.setPointerCapture).toHaveBeenCalledWith(1)
    fireEvent.pointerMove(sep, { pointerId: 1, clientX: 560 })
    expect(box.style.getPropertyValue('--split-w')).toBe('560px')
    expect(sep).toHaveAttribute('aria-valuenow', '560')
    expect(onCommit).not.toHaveBeenCalled()
    fireEvent.lostPointerCapture(sep, { pointerId: 1 })
    expect(box).not.toHaveAttribute('data-dragging')
    expect(onCommit).toHaveBeenCalledTimes(1)
    expect(onCommit).toHaveBeenCalledWith(560)
    // The pointer is gone: a late event does nothing.
    fireEvent.lostPointerCapture(sep, { pointerId: 1 })
    expect(onCommit).toHaveBeenCalledTimes(1)
  })

  it('clamps a drag to the minimum and to the maximum', () => {
    const { box, sep } = setup()
    fireEvent.pointerDown(sep, { button: 0, isPrimary: true, pointerId: 1, clientX: 500 })
    fireEvent.pointerMove(sep, { pointerId: 1, clientX: -2000 })
    expect(box.style.getPropertyValue('--split-w')).toBe('360px')
    fireEvent.pointerMove(sep, { pointerId: 1, clientX: 5000 })
    expect(box.style.getPropertyValue('--split-w')).toBe('832px')
    fireEvent.lostPointerCapture(sep, { pointerId: 1 })
  })

  it('commits nothing when the pointer never moved', () => {
    const { sep, onCommit } = setup()
    fireEvent.pointerDown(sep, { button: 0, isPrimary: true, pointerId: 1, clientX: 500 })
    fireEvent.lostPointerCapture(sep, { pointerId: 1 })
    expect(onCommit).not.toHaveBeenCalled()
  })

  it('takes the drag\'s marks off the container when it goes mid-drag', () => {
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
      const id = this.getAttribute('data-testid')
      return rect(id === 'box' ? 1200 : 500)
    })
    vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(8)
    const onCommit = vi.fn()
    const frame = (divider: boolean) => (
      <div data-testid="box">
        <div data-testid="left">left</div>
        {divider && <PaneDivider id="tasks" controls="left" onCommit={onCommit} label="Resize" />}
        <div>right</div>
      </div>
    )
    const view = render(frame(true))
    const box = view.getByTestId('box')
    const sep = view.getByRole('separator')
    sep.setPointerCapture = vi.fn()
    fireEvent.pointerDown(sep, { button: 0, isPrimary: true, pointerId: 1, clientX: 500 })
    fireEvent.pointerMove(sep, { pointerId: 1, clientX: 560 })
    expect(box).toHaveAttribute('data-dragging')
    view.rerender(frame(false))
    expect(box).not.toHaveAttribute('data-dragging')
    expect(box.style.getPropertyValue('--split-w')).toBe('')
    expect(onCommit).not.toHaveBeenCalled()
  })

  it('ignores a press that is not the primary button', () => {
    const { box, sep, onCommit } = setup()
    fireEvent.pointerDown(sep, { button: 2, isPrimary: true, pointerId: 1, clientX: 500 })
    expect(box).not.toHaveAttribute('data-dragging')
    expect(sep.setPointerCapture).not.toHaveBeenCalled()
    fireEvent.pointerMove(sep, { pointerId: 1, clientX: 560 })
    fireEvent.lostPointerCapture(sep, { pointerId: 1 })
    expect(box.style.getPropertyValue('--split-w')).toBe('')
    expect(onCommit).not.toHaveBeenCalled()
  })
})

import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, renderHook } from '@testing-library/react'
import { clearSplit, readSplit, splitKey, useSplit, writeSplit } from './split'

afterEach(() => {
  localStorage.clear()
  vi.restoreAllMocks()
})

describe('the saved split width', () => {
  it('keys each split on its own', () => {
    expect(splitKey('tasks')).toBe('smylte-split-tasks')
    expect(splitKey('today')).toBe('smylte-split-today')
  })

  it('round-trips a width, rounded, and clears it', () => {
    expect(readSplit('tasks')).toBeNull()
    writeSplit('tasks', 560.4)
    expect(localStorage.getItem('smylte-split-tasks')).toBe('560')
    expect(readSplit('tasks')).toBe(560)
    expect(readSplit('today')).toBeNull()
    clearSplit('tasks')
    expect(readSplit('tasks')).toBeNull()
  })

  it.each(['abc', '-5', '0', 'NaN', '1e999', ''])('reads %j as nothing', (junk) => {
    localStorage.setItem('smylte-split-tasks', junk)
    expect(readSplit('tasks')).toBeNull()
  })

  it('swallows a storage that throws', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('denied') })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('full') })
    vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => { throw new Error('denied') })
    expect(readSplit('tasks')).toBeNull()
    expect(() => writeSplit('tasks', 500)).not.toThrow()
    expect(() => clearSplit('tasks')).not.toThrow()
  })
})

describe('useSplit', () => {
  it('starts from the saved width and styles the container with it', () => {
    localStorage.setItem('smylte-split-today', '700')
    const { result } = renderHook(() => useSplit('today'))
    expect(result.current.width).toBe(700)
    expect(result.current.style).toEqual({ '--split-w': '700px' })
  })

  it('has no style without a saved width', () => {
    const { result } = renderHook(() => useSplit('tasks'))
    expect(result.current.width).toBeNull()
    expect(result.current.style).toEqual({})
  })

  it('commits a width to storage and state, and null clears both', () => {
    const { result } = renderHook(() => useSplit('tasks'))
    act(() => result.current.commit(612.6))
    expect(result.current.width).toBe(613)
    expect(localStorage.getItem('smylte-split-tasks')).toBe('613')
    expect(result.current.style).toEqual({ '--split-w': '613px' })
    act(() => result.current.commit(null))
    expect(result.current.width).toBeNull()
    expect(localStorage.getItem('smylte-split-tasks')).toBeNull()
    expect(result.current.style).toEqual({})
  })
})

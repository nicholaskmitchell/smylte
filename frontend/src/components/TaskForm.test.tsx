// TaskForm on its own, as the split pane mounts it: no frame, a live `task`
// prop that can change under it, and a baseline of its own. The modal's cases
// stay in TasksView.test.tsx and back.test.tsx, which is what proves the
// refactor; this file is for what only the pane asks of the form.
import { describe, expect, it, vi } from 'vitest'
import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { TaskForm, type TaskDraft } from './TaskModal'
import type { List, Task } from '../api'
import { blankValues } from './AddMultipleModal'

const task = (o: Partial<Task> = {}): Task => ({
  uid: 'u1', list: 'l1', summary: 'Ship it', notes: null, status: 'NEEDS-ACTION',
  completed: false, cancelled: false, parked: false, parked_at: null,
  original_due: null, original_due_is_date: false, original_due_moved: false,
  priority: null, priority_label: 'none',
  percent_complete: null, due: null, due_is_date: true, start: null, start_is_date: true,
  tags: [], parent: null, children: [], child_count: 0, completed_child_count: 0,
  derived_percent: null, pinned: false, sort_order: null,
  completed_at: null, kanban_column: null, estimated_minutes: null, notify_minutes_before: null, has_rrule: false,
  created: null, last_modified: null,
  href: '/l1/u1.ics', etag: '"1"', ...o,
})

const lists: List[] = [{
  id: 'l1', href: '/l1/', name: 'Work', is_task_list: true, is_calendar: false,
  open_count: 0, task_count: 0, event_count: 0, total: 0, color: null,
}]

const blank = () => blankValues('l1')

type Extra = Partial<React.ComponentProps<typeof TaskForm>>

/** A harness that can swap the `task` prop and bump `rebase`, as the pane's owner does. */
function mount(extra: Extra = {}, first: Task = task()) {
  const spies = { onSave: vi.fn(), onUnsaved: vi.fn(), onClose: vi.fn() }
  let swap: (t: Task) => void = () => {}
  let bump: () => void = () => {}
  function Harness() {
    const [t, setT] = useState(first)
    const [rebase, setRebase] = useState(0)
    swap = setT
    bump = () => setRebase((r) => r + 1)
    return (
      <TaskForm task={t} lists={lists} defaultList="l1" onClose={spies.onClose}
        onCreate={vi.fn()} onSave={spies.onSave} onDelete={vi.fn()} onMultiple={vi.fn()}
        onUnsaved={spies.onUnsaved} rebase={rebase} {...extra} />
    )
  }
  const view = render(<Harness />)
  return {
    ...spies, ...view,
    swap: (t: Task) => act(() => swap(t)),
    rebase: () => act(() => bump()),
  }
}

const lastUnsaved = (fn: ReturnType<typeof vi.fn>) => fn.mock.calls[fn.mock.calls.length - 1]?.[0]

describe('TaskForm baseline', () => {
  it('a remote rename while open is not an edit, and Save does not send it back', async () => {
    const { swap, onSave, onUnsaved } = mount()
    await swap(task({ summary: 'Renamed elsewhere' }))
    expect(onUnsaved).not.toHaveBeenCalledWith(true)
    await userEvent.selectOptions(screen.getByLabelText('Priority'), 'high')
    expect(lastUnsaved(onUnsaved)).toBe(true)
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(onSave).toHaveBeenCalledTimes(1)
    const patch = onSave.mock.calls[0]![0]
    expect(patch).toHaveProperty('priority')
    expect(patch).not.toHaveProperty('summary')
  })

  it('rebase makes the saved task the baseline and keeps what was typed', async () => {
    const { swap, rebase, onUnsaved } = mount()
    const title = screen.getByLabelText('Title')
    await userEvent.clear(title)
    await userEvent.type(title, 'New title')
    expect(lastUnsaved(onUnsaved)).toBe(true)
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await swap(task({ summary: 'New title' }))
    await rebase()
    expect(lastUnsaved(onUnsaved)).toBe(false)
    expect(screen.getByLabelText('Title')).toHaveValue('New title')
  })

  it('rebase leaves input typed after the save unsaved', async () => {
    const { swap, rebase, onUnsaved } = mount()
    const title = screen.getByLabelText('Title')
    await userEvent.clear(title)
    await userEvent.type(title, 'New title')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await userEvent.type(title, '!')
    await swap(task({ summary: 'New title' }))
    await rebase()
    expect(lastUnsaved(onUnsaved)).toBe(true)
    expect(title).toHaveValue('New title!')
  })

  it('rebase carries a field changed elsewhere forward, and the next Save sends nothing', async () => {
    const { swap, rebase, onSave, onUnsaved } = mount({ saveAware: true })
    await swap(task({ summary: 'Renamed elsewhere' }))
    await userEvent.type(screen.getByLabelText('Notes'), 'call first')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(onSave).toHaveBeenCalledTimes(1)
    expect(onSave.mock.calls[0]![0]).toEqual({ notes: 'call first' })
    await swap(task({ summary: 'Renamed elsewhere', notes: 'call first' }))
    await rebase()
    expect(screen.getByLabelText('Title')).toHaveValue('Renamed elsewhere')
    expect(lastUnsaved(onUnsaved)).toBe(false)
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(onSave).toHaveBeenCalledTimes(1)
  })

  it('rebase keeps a field typed in during the round trip, and moves the others', async () => {
    const { swap, rebase, onUnsaved } = mount()
    await userEvent.type(screen.getByLabelText('Notes'), 'call first')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await userEvent.type(screen.getByLabelText('Title'), '!')
    await swap(task({ notes: 'call first', priority_label: 'high' }))
    await rebase()
    expect(screen.getByLabelText('Title')).toHaveValue('Ship it!')
    expect(screen.getByLabelText('Notes')).toHaveValue('call first')
    expect(screen.getByLabelText('Priority')).toHaveValue('high')
    expect(lastUnsaved(onUnsaved)).toBe(true)
  })

  it('rebase adopts what the server made of a sent value, and is clean', async () => {
    const { swap, rebase, onSave, onUnsaved } = mount()
    const title = screen.getByLabelText('Title')
    await userEvent.clear(title)
    await userEvent.type(title, 'foo ')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(onSave.mock.calls[0]![0]).toEqual({ summary: 'foo ' })
    await swap(task({ summary: 'foo' }))
    await rebase()
    expect(title).toHaveValue('foo')
    expect(lastUnsaved(onUnsaved)).toBe(false)
  })

  it('rebase keeps a reminder just sent while the row still has the old one, and reads unsaved', async () => {
    const onReminderChange = vi.fn()
    const { swap, rebase, onUnsaved } = mount({ onReminderChange })
    const reminder = () => screen.getByLabelText('How long before this to send a reminder')
    await userEvent.selectOptions(reminder(), '30')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(onReminderChange).toHaveBeenCalledWith(30)
    // The PATCH's row, built before the reminder's own write landed.
    await swap(task({ notify_minutes_before: null }))
    await rebase()
    expect(reminder()).toHaveValue('30')
    expect(lastUnsaved(onUnsaved)).toBe(true)
  })

  it('a draft restores everything, the baseline included', () => {
    const base = task()
    // The live summary, but not the draft's baseline: unsaved only if the
    // baseline came from the draft.
    const draft: TaskDraft = {
      summary: 'Something live', notes: '', reminder: null, movedNow: false, base, rebased: 0,
      vals: { ...blank(), listId: 'l1' }, start: { ...blank(), listId: 'l1' },
    }
    const { onUnsaved } = mount({ draft }, task({ summary: 'Something live' }))
    expect(screen.getByLabelText('Title')).toHaveValue('Something live')
    expect(lastUnsaved(onUnsaved)).toBe(true)
  })

  it('reports each change to onDraft, and nothing for the state it opened with', async () => {
    const onDraft = vi.fn()
    mount({ onDraft })
    expect(onDraft).not.toHaveBeenCalled()
    await userEvent.type(screen.getByLabelText('Title'), '!')
    expect(onDraft).toHaveBeenCalled()
    expect(onDraft.mock.calls[onDraft.mock.calls.length - 1]![0].summary).toBe('Ship it!')
  })
})

describe('TaskForm as the pane', () => {
  it('idPrefix moves the title, reminder and notes ids', () => {
    const { container } = mount({ idPrefix: 'task-pane' })
    expect(container.querySelector('#task-pane-title')).not.toBeNull()
    expect(container.querySelector('#task-pane-reminder')).not.toBeNull()
    expect(container.querySelector('#task-pane-notes')).not.toBeNull()
    expect(container.querySelector('#task-title')).toBeNull()
  })

  it('keeps the modal ids by default', () => {
    const { container } = mount()
    expect(container.querySelector('#task-title')).not.toBeNull()
  })

  it('saveAware: Save is aria-disabled until a change, and ignores presses then', async () => {
    const { onSave } = mount({ saveAware: true })
    const save = screen.getByRole('button', { name: 'Save' })
    expect(save).toHaveAttribute('aria-disabled', 'true')
    await userEvent.click(save)
    expect(onSave).not.toHaveBeenCalled()
    await userEvent.type(screen.getByLabelText('Title'), '!')
    expect(screen.getByRole('button', { name: 'Save' })).not.toHaveAttribute('aria-disabled')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(onSave).toHaveBeenCalledTimes(1)
  })
})

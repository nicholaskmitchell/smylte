import { useState } from 'react'
import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { TasksView } from './TasksView'
import { DataProvider } from '../data'
import { setCacheUser } from '../cache'
import { ShellProvider } from '../shell'
import { pressBack, withPrompt } from '../test/back'
import { setBreakpoint } from '../test/setup'
import { api, type List, type Task, type TasksViewMode } from '../api'
import type { Layout } from '../layout'

// Tasks on a wide window under the sidebar layout: the list on the left, the
// open task beside it (TaskPane) rather than over it. Everything else about
// the editor is TasksView.test.tsx's and TaskForm.test.tsx's, and is not
// repeated here.
vi.mock('../api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('../api')>()
  const mocked = Object.fromEntries(Object.keys(mod.api).map((k) => [k, vi.fn()]))
  return { ...mod, api: mocked, subscribe: vi.fn(() => () => {}) }
})

const m = vi.mocked(api)

const pad = (n: number) => String(n).padStart(2, '0')
const today = () => {
  const d = new Date()
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

const task = (o: Partial<Task> = {}): Task => ({
  uid: 'u1', list: 'l1', summary: 'Ship it', notes: null, status: 'NEEDS-ACTION',
  completed: false, cancelled: false, parked: false, parked_at: null,
  original_due: null, original_due_is_date: false, original_due_moved: false,
  priority: null, priority_label: 'none',
  percent_complete: null, due: null, due_is_date: true, start: null, start_is_date: true,
  tags: [],
  parent: null, children: [], child_count: 0, completed_child_count: 0,
  derived_percent: null, pinned: false, sort_order: null,
  completed_at: null, kanban_column: null, estimated_minutes: null, notify_minutes_before: null, has_rrule: false,
  created: null, last_modified: null,
  href: '/l1/u1.ics', etag: '"1"', ...o,
})

const work: List = {
  id: 'l1', href: '/l1/', name: 'Work', is_task_list: true, is_calendar: false,
  open_count: 0, task_count: 0, event_count: 0, total: 0, color: '#D9480F',
}
const home: List = { ...work, id: 'l2', href: '/l2/', name: 'Home' }

const alpha = task({ uid: 'a1', summary: 'Alpha', due: today() })
const bravo = task({ uid: 'b1', summary: 'Bravo', due: today() })
const charlie = task({ uid: 'c1', summary: 'Charlie', due: today() })

const PANE_EMPTY = '[placeholder: one short line in the empty right pane of Tasks, naming the state (no task open), not an instruction]'

/** The window's width, as `useMinWidth` reads it. */
function width(w: number, notify = true) {
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: w })
  if (notify) act(() => { window.dispatchEvent(new Event('resize')) })
}

let slot: HTMLElement | null = null

function setup({ view = 'list', showCompleted = false, layout = 'sidebar', w = 1440 }: {
  view?: TasksViewMode; showCompleted?: boolean; layout?: Layout; w?: number
} = {}) {
  width(w, false)
  // A real slot, as App's sidebar provides it, so the collections (and the
  // Completed and Parked toggles) render under the sidebar layout.
  slot = document.createElement('div')
  document.body.appendChild(slot)
  const shell = { layout, navSlot: layout === 'sidebar' ? slot : null, navCollapsed: false }
  const Harness = ({ rev }: { rev: number }) => {
    const [collapsed, setCollapsed] = useState<string[]>([])
    return withPrompt(
      <ShellProvider value={shell}>
        <DataProvider rev={rev} onExpire={vi.fn()}>
          <TasksView onExpire={vi.fn()} view={view} onView={vi.fn()}
            sideCollapsed={false} onToggleSide={vi.fn()}
            hiddenLists={[]} onHiddenListsChange={vi.fn()}
            groups={[]} onGroupsChange={vi.fn()}
            collapsedGroups={[]} onCollapsedGroupsChange={vi.fn()}
            collapsedTasks={collapsed} onCollapsedTasksChange={setCollapsed}
            showCompleted={showCompleted} />
        </DataProvider>
      </ShellProvider>,
    )
  }
  const { rerender } = render(<Harness rev={0} />)
  return {
    user: userEvent.setup(),
    bumpRev: (rev: number) => rerender(<Harness rev={rev} />),
  }
}

const detailEl = () => document.querySelector<HTMLElement>('.task-pane-detail')
const paneTitle = () => document.querySelector<HTMLInputElement>('#task-pane-title')
const rowBody = (title: string) => screen.getByText(title).closest('.task-body') as HTMLElement
const saveBtn = () => within(detailEl()!).getByRole('button', { name: 'Save' })
const noDialog = () => expect(screen.queryByRole('dialog', { name: 'Task' })).not.toBeInTheDocument()
/** Focus is somewhere the owner can carry on from: a row, or the pane. */
const focusLanded = () => {
  const at = document.activeElement
  expect(at).not.toBe(document.body)
  expect(at?.closest('#tasks-list-pane, .task-pane')).not.toBeNull()
}

async function openRow(user: ReturnType<typeof userEvent.setup>, title: string) {
  await user.click(await screen.findByText(title))
  await waitFor(() => expect(paneTitle()).toHaveValue(title))
}

let errSpy: ReturnType<typeof vi.spyOn>

beforeEach(() => {
  vi.clearAllMocks()
  setCacheUser('')
  localStorage.clear()
  m.lists.mockResolvedValue([work, home])
  m.tasks.mockImplementation(async (id: string) => (id === 'l1' ? [alpha, bravo, charlie] : []))
  errSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
})

afterEach(() => {
  errSpy.mockRestore()
  width(1024, false)
  slot?.remove()
  slot = null
  document.documentElement.removeAttribute('data-surface')
})

describe('<TasksView> split: the empty pane', () => {
  it('shows a line under a preset, and no drawing', async () => {
    setup()
    await screen.findByText('Alpha')
    const blank = document.querySelector('.task-pane > .task-pane-blank')!
    expect(blank).not.toBeNull()
    expect(blank).toHaveTextContent(PANE_EMPTY)
    expect(blank.querySelector('.view-drawing')).toBeNull()
    // Beside the list, after the divider.
    expect(screen.getByRole('separator', { name: /placeholder/ })).toHaveAttribute('aria-controls', 'tasks-list-pane')
    expect(document.querySelector('.work')).toHaveAttribute('data-split')
  })

  it('shows the drawing under Field notes, and no line', async () => {
    document.documentElement.setAttribute('data-surface', 'app')
    setup()
    await screen.findByText('Alpha')
    const blank = document.querySelector('.task-pane-blank')!
    expect(blank.querySelector('.view-drawing.task-pane-drawing')).not.toBeNull()
    expect(blank.querySelector('.task-pane-empty')).toBeNull()
    expect(blank).not.toHaveTextContent(PANE_EMPTY)
  })

  it('draws one illustration when the list is empty too', async () => {
    document.documentElement.setAttribute('data-surface', 'app')
    m.tasks.mockResolvedValue([])
    setup()
    await screen.findByText('Nothing to do here.')
    expect(document.querySelectorAll('.view-drawing')).toHaveLength(1)
    expect(document.querySelector('.task-pane .view-drawing')).not.toBeNull()
  })
})

describe('<TasksView> split: opening a task', () => {
  it('opens it beside the list, not over it', async () => {
    const { user } = setup()
    await openRow(user, 'Alpha')
    noDialog()
    expect(detailEl()).toHaveAccessibleName('Task')
    expect(detailEl()!.contains(document.activeElement)).toBe(true)
    expect(rowBody('Alpha')).toHaveAttribute('aria-current', 'true')
    expect(rowBody('Alpha').closest('.task')).toHaveAttribute('data-open')
    expect(rowBody('Bravo')).not.toHaveAttribute('aria-current')
  })

  it('keeps it open on Save, with focus where it was, and Save no longer needed', async () => {
    m.patchTask.mockResolvedValue({ ...alpha, summary: 'Alpha two' })
    const { user } = setup()
    await openRow(user, 'Alpha')
    expect(saveBtn()).toHaveAttribute('aria-disabled', 'true')
    await user.clear(paneTitle()!)
    await user.type(paneTitle()!, 'Alpha two')
    expect(saveBtn()).not.toHaveAttribute('aria-disabled')
    const save = saveBtn()
    await user.click(save)
    await waitFor(() => expect(m.patchTask).toHaveBeenCalledWith('l1', 'a1', { summary: 'Alpha two' }))
    await waitFor(() => expect(saveBtn()).toHaveAttribute('aria-disabled', 'true'))
    expect(paneTitle()).toHaveValue('Alpha two')
    expect(detailEl()).not.toBeNull()
    // The same element, not a new one: the form did not remount.
    expect(document.activeElement).toBe(save)
    expect(screen.getByText('Alpha two', { selector: '.task-title' })).toBeInTheDocument()
  })

  it('keeps a failed save unsaved, so the next Save sends it again', async () => {
    m.patchTask.mockRejectedValueOnce(new Error('boom'))
    m.patchTask.mockResolvedValueOnce({ ...alpha, summary: 'Alpha two' })
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.clear(paneTitle()!)
    await user.type(paneTitle()!, 'Alpha two')
    await user.click(saveBtn())
    await waitFor(() => expect(m.patchTask).toHaveBeenCalledTimes(1))
    // Rolled back on the row, and still typed in the form.
    await waitFor(() => expect(screen.getByText('Alpha', { selector: '.task-title' })).toBeInTheDocument())
    expect(paneTitle()).toHaveValue('Alpha two')
    expect(saveBtn()).not.toHaveAttribute('aria-disabled')
    await user.click(saveBtn())
    await waitFor(() => expect(m.patchTask).toHaveBeenCalledTimes(2))
    expect(m.patchTask.mock.calls[1]).toEqual(['l1', 'a1', { summary: 'Alpha two' }])
  })
})

describe('<TasksView> split: a task renamed elsewhere while open', () => {
  // As a refetch after another client's write would land it.
  const renamed = async (bumpRev: (rev: number) => void) => {
    m.tasks.mockImplementation(async (id: string) =>
      (id === 'l1' ? [{ ...alpha, summary: 'Alpha renamed' }, bravo, charlie] : []))
    bumpRev(1)
    await screen.findByText('Alpha renamed')
  }

  it('sends only what was edited here', async () => {
    m.patchTask.mockResolvedValue({ ...alpha, summary: 'Alpha renamed', notes: 'call first' })
    const { user, bumpRev } = setup()
    await openRow(user, 'Alpha')
    await renamed(bumpRev)
    // Not unsaved by the rename itself.
    expect(saveBtn()).toHaveAttribute('aria-disabled', 'true')
    await user.type(within(detailEl()!).getByLabelText('Notes'), 'call first')
    await user.click(saveBtn())
    await waitFor(() => expect(m.patchTask).toHaveBeenCalled())
    expect(m.patchTask.mock.calls[0][2]).toEqual({ notes: 'call first' })
  })

  it('does not ask before switching to another row, after a Save too', async () => {
    m.patchTask.mockResolvedValue({ ...alpha, summary: 'Alpha renamed', notes: 'call first' })
    const { user, bumpRev } = setup()
    await openRow(user, 'Alpha')
    await renamed(bumpRev)
    await user.type(within(detailEl()!).getByLabelText('Notes'), 'call first')
    await user.click(saveBtn())
    await waitFor(() => expect(saveBtn()).toHaveAttribute('aria-disabled', 'true'))
    expect(paneTitle()).toHaveValue('Alpha renamed')
    await user.click(screen.getByText('Bravo'))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    await waitFor(() => expect(paneTitle()).toHaveValue('Bravo'))
  })
})

describe('<TasksView> split: a subtask shown under its open parent', () => {
  it.each([
    ['done', { completed: true, status: 'COMPLETED' }],
    ['parked', { parked: true, parked_at: '2026-09-01T10:00:00Z' }],
  ] as const)('opens a %s one, and it stays open', async (_, state) => {
    const kid = task({ uid: 'k1', summary: 'Kiddo', parent: 'a1', ...state })
    m.tasks.mockImplementation(async (id: string) => (id === 'l1' ? [alpha, bravo, kid] : []))
    const { user } = setup()
    await openRow(user, 'Kiddo')
    await act(async () => { await new Promise((r) => setTimeout(r, 50)) })
    expect(detailEl()).not.toBeNull()
    expect(paneTitle()).toHaveValue('Kiddo')
    expect(rowBody('Kiddo')).toHaveAttribute('aria-current', 'true')
  })
})

describe('<TasksView> split: a Save in flight', () => {
  /** A PATCH the test answers. */
  const held = () => {
    const h: { resolve: (t: Task) => void; reject: (e: Error) => void } = {
      resolve: () => {}, reject: () => {},
    }
    m.patchTask.mockImplementation(() => new Promise<Task>((res, rej) => {
      h.resolve = res
      h.reject = rej
    }))
    return h
  }
  const typeAndSave = async (user: ReturnType<typeof userEvent.setup>) => {
    await openRow(user, 'Alpha')
    await user.type(paneTitle()!, '!')
    await user.click(saveBtn())
    await waitFor(() => expect(m.patchTask).toHaveBeenCalledTimes(1))
  }

  it('sends one PATCH for two quick Saves, and says Save is not needed meanwhile', async () => {
    const h = held()
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.type(paneTitle()!, '!')
    await user.click(saveBtn())
    await user.click(saveBtn())
    expect(m.patchTask).toHaveBeenCalledTimes(1)
    expect(saveBtn()).toHaveAttribute('aria-disabled', 'true')
    await act(async () => { h.resolve({ ...alpha, summary: 'Alpha!' }) })
    await waitFor(() => expect(saveBtn()).toHaveAttribute('aria-disabled', 'true'))
    expect(m.patchTask).toHaveBeenCalledTimes(1)
  })

  it('makes Back wait, with no question', async () => {
    const h = held()
    const { user } = setup()
    await typeAndSave(user)
    expect(pressBack()).toBe(true)
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(detailEl()).not.toBeNull()
    expect(paneTitle()).toHaveValue('Alpha!')
    await act(async () => { h.resolve({ ...alpha, summary: 'Alpha!' }) })
  })

  it('ignores a row clicked meanwhile, and opens it without asking once the save has landed', async () => {
    const h = held()
    const { user } = setup()
    await typeAndSave(user)
    await user.click(screen.getByText('Bravo'))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(paneTitle()).toHaveValue('Alpha!')
    // Painted already, as the write is.
    expect(rowBody('Alpha!')).toHaveAttribute('aria-current', 'true')
    await act(async () => { h.resolve({ ...alpha, summary: 'Alpha!' }) })
    await waitFor(() => expect(paneTitle()).not.toHaveAttribute('readonly'))
    await act(async () => { await new Promise((r) => setTimeout(r, 50)) })
    expect(paneTitle()).toHaveValue('Alpha!')
    expect(rowBody('Alpha!')).toHaveAttribute('aria-current', 'true')
    expect(rowBody('Bravo')).not.toHaveAttribute('aria-current')
    await user.click(screen.getByText('Bravo'))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    await waitFor(() => expect(paneTitle()).toHaveValue('Bravo'))
    expect(rowBody('Bravo')).toHaveAttribute('aria-current', 'true')
  })

  it('stays on the input when the save fails', async () => {
    const h = held()
    const { user } = setup()
    await typeAndSave(user)
    await user.click(screen.getByText('Bravo'))
    await act(async () => { h.reject(new Error('boom')) })
    await waitFor(() => expect(saveBtn()).not.toHaveAttribute('aria-disabled'))
    expect(paneTitle()).toHaveValue('Alpha!')
    expect(rowBody('Alpha')).toHaveAttribute('aria-current', 'true')
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  it('ignores a row clicked meanwhile when the save fails, and asks about it afterwards', async () => {
    const h = held()
    const { user } = setup()
    await typeAndSave(user)
    await user.click(screen.getByText('Bravo'))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    await act(async () => { h.reject(new Error('boom')) })
    await waitFor(() => expect(paneTitle()).not.toHaveAttribute('readonly'))
    expect(paneTitle()).toHaveValue('Alpha!')
    expect(saveBtn()).not.toHaveAttribute('aria-disabled')
    expect(rowBody('Alpha')).toHaveAttribute('aria-current', 'true')
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    await user.click(screen.getByText('Bravo'))
    expect(await screen.findByRole('alertdialog', { name: 'Discard changes?' })).toBeInTheDocument()
    expect(paneTitle()).toHaveValue('Alpha!')
  })

  it('makes the fields read-only meanwhile, and editable once the save has landed', async () => {
    const h = held()
    const { user } = setup()
    await typeAndSave(user)
    const notes = within(detailEl()!).getByLabelText('Notes')
    await user.type(paneTitle()!, '?')
    await user.type(notes, 'typed in flight')
    expect(paneTitle()).toHaveValue('Alpha!')
    expect(notes).toHaveValue('')
    expect(within(detailEl()!).getByLabelText('List')).toBeDisabled()
    expect(within(detailEl()!).getByLabelText('How long before this to send a reminder')).toBeDisabled()
    await act(async () => { h.resolve({ ...alpha, summary: 'Alpha!' }) })
    await waitFor(() => expect(paneTitle()).not.toHaveAttribute('readonly'))
    expect(notes).not.toHaveAttribute('readonly')
    expect(within(detailEl()!).getByLabelText('List')).toBeEnabled()
    await user.type(paneTitle()!, '?')
    await user.type(notes, 'after')
    expect(paneTitle()).toHaveValue('Alpha!?')
    expect(notes).toHaveValue('after')
  })

  it('keeps input typed in the modal, once the window has narrowed during the save, for the pane', async () => {
    const h = held()
    const { user } = setup()
    await typeAndSave(user)
    width(1000)
    const dialog = await screen.findByRole('dialog', { name: 'Task' })
    await user.type(within(dialog).getByLabelText('Notes'), 'typed in the modal')
    await act(async () => { h.resolve({ ...alpha, summary: 'Alpha!' }) })
    width(1440)
    await waitFor(() => expect(detailEl()).not.toBeNull())
    expect(within(detailEl()!).getByLabelText('Notes')).toHaveValue('typed in the modal')
    expect(paneTitle()).toHaveValue('Alpha!')
  })

  /** Leaves the open task with its save in flight, by the route that does not
   *  wait for it in one mounted view: the window narrows, ✕ in the modal, and it
   *  widens again. */
  const closeInModal = async (user: ReturnType<typeof userEvent.setup>) => {
    width(1000)
    const dialog = await screen.findByRole('dialog', { name: 'Task' })
    await user.click(within(dialog).getByRole('button', { name: 'Close' }))
    noDialog()
    width(1440)
    await waitFor(() => expect(document.querySelector('.task-pane-blank')).not.toBeNull())
  }

  it('keeps a newer save in flight when an older one finishes first', async () => {
    const answers: ((t: Task) => void)[] = []
    m.patchTask.mockImplementation(() => new Promise<Task>((res) => { answers.push(res) }))
    const { user } = setup()
    await typeAndSave(user)
    await closeInModal(user)
    await openRow(user, 'Charlie')
    await user.type(paneTitle()!, '!')
    await user.click(saveBtn())
    await waitFor(() => expect(m.patchTask).toHaveBeenCalledTimes(2))
    await act(async () => { answers[0]!({ ...alpha, summary: 'Alpha!' }) })
    expect(saveBtn()).toHaveAttribute('aria-disabled', 'true')
    expect(paneTitle()).toHaveAttribute('readonly')
    await user.click(saveBtn())
    expect(m.patchTask).toHaveBeenCalledTimes(2)
    await act(async () => { answers[1]!({ ...charlie, summary: 'Charlie!' }) })
    await waitFor(() => expect(paneTitle()).not.toHaveAttribute('readonly'))
    expect(paneTitle()).toHaveValue('Charlie!')
  })

  /** Alpha saved, Charlie saved, and Alpha saved again, each in flight, each
   *  left by ✕ in the modal before the next is opened. */
  const threeSaves = async () => {
    const answers: { resolve: (t: Task) => void; reject: (e: Error) => void }[] = []
    m.patchTask.mockImplementation(() => new Promise<Task>((resolve, reject) => {
      answers.push({ resolve, reject })
    }))
    const { user } = setup()
    await typeAndSave(user)
    await closeInModal(user)
    await openRow(user, 'Charlie')
    await user.type(paneTitle()!, '!')
    await user.click(saveBtn())
    await waitFor(() => expect(m.patchTask).toHaveBeenCalledTimes(2))
    await closeInModal(user)
    // Not busy: the save in flight is Charlie's now.
    await openRow(user, 'Alpha!')
    expect(paneTitle()).not.toHaveAttribute('readonly')
    await user.type(paneTitle()!, '?')
    await user.click(saveBtn())
    await waitFor(() => expect(m.patchTask).toHaveBeenCalledTimes(3))
    await act(async () => { answers[0]!.resolve({ ...alpha, summary: 'Alpha!' }) })
    expect(saveBtn()).toHaveAttribute('aria-disabled', 'true')
    expect(paneTitle()).toHaveAttribute('readonly')
    expect(paneTitle()).toHaveValue('Alpha!?')
    return answers
  }

  it("keeps a save's own busy when an older save of the same task lands", async () => {
    const answers = await threeSaves()
    await act(async () => { answers[2]!.resolve({ ...alpha, summary: 'Alpha!?' }) })
    await waitFor(() => expect(paneTitle()).not.toHaveAttribute('readonly'))
    expect(paneTitle()).toHaveValue('Alpha!?')
    await act(async () => { answers[1]!.resolve({ ...charlie, summary: 'Charlie!' }) })
  })

  it('keeps the newer input unsaved when an older save lands and the newer one fails', async () => {
    const answers = await threeSaves()
    await act(async () => { answers[2]!.reject(new Error('boom')) })
    await waitFor(() => expect(paneTitle()).not.toHaveAttribute('readonly'))
    expect(paneTitle()).toHaveValue('Alpha!?')
    expect(saveBtn()).not.toHaveAttribute('aria-disabled')
    expect(screen.getByText('Alpha!', { selector: '.task-title' })).toBeInTheDocument()
    await act(async () => { answers[1]!.resolve({ ...charlie, summary: 'Charlie!' }) })
  })

  it.each([
    ['✕', async (user: ReturnType<typeof userEvent.setup>) => {
      await user.click(within(detailEl()!).getByRole('button', { name: 'Close' }))
    }],
    ['Escape', async (user: ReturnType<typeof userEvent.setup>) => {
      await user.click(paneTitle()!)
      await user.keyboard('{Escape}')
    }],
  ] as const)('waits on %s, and closes on it once the save has landed', async (_, close) => {
    const h = held()
    const { user } = setup()
    await typeAndSave(user)
    expect(within(detailEl()!).getByRole('button', { name: 'Close' }))
      .toHaveAttribute('aria-disabled', 'true')
    await close(user)
    expect(detailEl()).not.toBeNull()
    expect(paneTitle()).toHaveValue('Alpha!')
    await act(async () => { h.resolve({ ...alpha, summary: 'Alpha!' }) })
    await waitFor(() => expect(paneTitle()).not.toHaveAttribute('readonly'))
    expect(within(detailEl()!).getByRole('button', { name: 'Close' }))
      .not.toHaveAttribute('aria-disabled')
    await close(user)
    expect(detailEl()).toBeNull()
  })

  it.each([
    // Under Field notes, where the editor carries "+ sub".
    ['Add subtask', () => { document.documentElement.setAttribute('data-surface', 'app') },
      () => !!screen.queryByPlaceholderText('Subtask')],
    ['Delete', () => { m.deleteTask.mockResolvedValue(null) },
      () => m.deleteTask.mock.calls.length > 0],
  ] as const)('ignores %s meanwhile, and takes it once the save has landed', async (name, arrange, acted) => {
    arrange()
    const h = held()
    const { user } = setup()
    await typeAndSave(user)
    const button = () => within(detailEl()!).getByRole('button', { name })
    expect(button()).toHaveAttribute('aria-disabled', 'true')
    await user.click(button())
    await act(async () => { await new Promise((r) => setTimeout(r, 30)) })
    expect(detailEl()).not.toBeNull()
    expect(paneTitle()).toHaveValue('Alpha!')
    expect(acted()).toBe(false)
    await act(async () => { h.resolve({ ...alpha, summary: 'Alpha!' }) })
    await waitFor(() => expect(paneTitle()).not.toHaveAttribute('readonly'))
    expect(button()).not.toHaveAttribute('aria-disabled')
    await user.click(button())
    await waitFor(() => expect(acted()).toBe(true))
    expect(detailEl()).toBeNull()
  })

  it('rebases the modal when the save lands with the window narrow, so the pane comes back clean', async () => {
    const h = held()
    const { user } = setup()
    await typeAndSave(user)
    width(1000)
    await screen.findByRole('dialog', { name: 'Task' })
    await act(async () => { h.resolve({ ...alpha, summary: 'Alpha!' }) })
    await act(async () => { await new Promise((r) => setTimeout(r, 30)) })
    width(1440)
    await waitFor(() => expect(detailEl()).not.toBeNull())
    expect(paneTitle()).toHaveValue('Alpha!')
    expect(saveBtn()).toHaveAttribute('aria-disabled', 'true')
    await user.click(screen.getByText('Bravo'))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    await waitFor(() => expect(paneTitle()).toHaveValue('Bravo'))
  })

  it('ignores the late or moved answer meanwhile', async () => {
    const day = (n: number) => {
      const d = new Date()
      d.setDate(d.getDate() + n)
      return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
    }
    const late = task({ uid: 'd1', summary: 'Dated', due: day(-30) })
    m.tasks.mockImplementation(async (id: string) => (id === 'l1' ? [late, bravo] : []))
    const h = held()
    const { user } = setup()
    await openRow(user, 'Dated')
    fireEvent.change(within(detailEl()!).getByLabelText('Due date'), { target: { value: day(5) } })
    await user.click(saveBtn())
    await waitFor(() => expect(m.patchTask).toHaveBeenCalledTimes(1))
    expect(m.patchTask.mock.calls[0][2]).toEqual({ due: day(5) })
    const moved = within(detailEl()!).getByRole('button', { name: 'Deadline moved' })
    expect(moved).toHaveAttribute('aria-disabled', 'true')
    expect(within(detailEl()!).getByRole('button', { name: 'Running late' }))
      .toHaveAttribute('aria-disabled', 'true')
    await user.click(moved)
    expect(moved).toHaveAttribute('aria-pressed', 'false')
    await act(async () => {
      h.resolve({ ...late, due: day(5), original_due: late.due, original_due_is_date: true })
    })
    await waitFor(() => expect(paneTitle()).not.toHaveAttribute('readonly'))
    expect(within(detailEl()!).getByRole('button', { name: 'Deadline moved' }))
      .toHaveAttribute('aria-pressed', 'false')
    expect(m.setDeadlineMoved).not.toHaveBeenCalled()
  })

  it("ignores Won't do meanwhile", async () => {
    const h = held()
    const { user } = setup()
    await typeAndSave(user)
    const wont = within(detailEl()!).getByRole('button', { name: /Won.t do/ })
    expect(wont).toHaveAttribute('aria-disabled', 'true')
    await user.click(wont)
    expect(m.patchTask).toHaveBeenCalledTimes(1)
    await act(async () => { h.resolve({ ...alpha, summary: 'Alpha!' }) })
    expect(m.patchTask).toHaveBeenCalledTimes(1)
    expect(detailEl()).not.toBeNull()
  })
})

describe('<TasksView> split: a reminder-only edit', () => {
  const reminderField = () => screen.getByLabelText('How long before this to send a reminder')

  it.each([['pane', 1440], ['modal', 1000]] as const)(
    'sends no PATCH from the %s, only the reminder', async (_, w) => {
      m.setTaskReminder.mockResolvedValue({ ...alpha, notify_minutes_before: 30 })
      const { user } = setup({ w })
      await user.click(await screen.findByText('Alpha'))
      await user.selectOptions(reminderField(), '30')
      await user.click(screen.getByRole('button', { name: 'Save' }))
      await waitFor(() => expect(m.setTaskReminder).toHaveBeenCalledWith('l1', 'a1', 30))
      await act(async () => { await new Promise((r) => setTimeout(r, 50)) })
      expect(m.patchTask).not.toHaveBeenCalled()
    })

  it('keeps the title saved and the reminder unsaved when only the reminder write fails', async () => {
    // The PATCH lands first; the reminder's own write fails after it.
    let land: (t: Task) => void = () => {}
    m.patchTask.mockImplementation(() => new Promise<Task>((res) => { land = res }))
    let fail: (e: Error) => void = () => {}
    m.setTaskReminder.mockImplementation(() => new Promise<Task>((_, rej) => { fail = rej }))
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.type(paneTitle()!, '!')
    await user.selectOptions(reminderField(), '30')
    await user.click(saveBtn())
    await waitFor(() => expect(m.patchTask).toHaveBeenCalledTimes(1))
    expect(m.setTaskReminder).toHaveBeenCalledWith('l1', 'a1', 30)
    await act(async () => { land({ ...alpha, summary: 'Alpha!' }) })
    await act(async () => { fail(new Error('boom')) })
    await waitFor(() => expect(paneTitle()).not.toHaveAttribute('readonly'))
    expect(paneTitle()).toHaveValue('Alpha!')
    expect(screen.getByText('Alpha!', { selector: '.task-title' })).toBeInTheDocument()
    expect(reminderField()).toHaveValue('30')
    expect(saveBtn()).not.toHaveAttribute('aria-disabled')
  })

  it('keeps a reminder that landed on the row when the PATCH beside it fails', async () => {
    m.setTaskReminder.mockResolvedValue({ ...alpha, notify_minutes_before: 30 })
    let fail: (e: Error) => void = () => {}
    m.patchTask.mockImplementation(() => new Promise<Task>((_, rej) => { fail = rej }))
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.type(paneTitle()!, '!')
    await user.selectOptions(reminderField(), '30')
    await user.click(saveBtn())
    await waitFor(() => expect(m.patchTask).toHaveBeenCalledTimes(1))
    expect(m.setTaskReminder).toHaveBeenCalledWith('l1', 'a1', 30)
    await act(async () => { await new Promise((r) => setTimeout(r, 20)) })
    await act(async () => { fail(new Error('boom')) })
    await waitFor(() => expect(paneTitle()).not.toHaveAttribute('readonly'))
    expect(screen.getByText('Alpha', { selector: '.task-title' })).toBeInTheDocument()
    // Opened again from the row, the editor shows the reminder the server took.
    await user.click(screen.getByText('Bravo'))
    await user.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Discard' }))
    await waitFor(() => expect(paneTitle()).toHaveValue('Bravo'))
    await openRow(user, 'Alpha')
    expect(reminderField()).toHaveValue('30')
  })

  it('keeps the new title on the row when the reminder answers before the PATCH', async () => {
    // The reminder ran first on the server, so its answer carries the old title.
    let landReminder: (t: Task) => void = () => {}
    m.setTaskReminder.mockImplementation(() => new Promise<Task>((res) => { landReminder = res }))
    let land: (t: Task) => void = () => {}
    m.patchTask.mockImplementation(() => new Promise<Task>((res) => { land = res }))
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.type(paneTitle()!, '!')
    await user.selectOptions(reminderField(), '30')
    await user.click(saveBtn())
    await waitFor(() => expect(m.patchTask).toHaveBeenCalledTimes(1))
    await act(async () => { landReminder({ ...alpha, notify_minutes_before: 30 }) })
    await act(async () => { await new Promise((r) => setTimeout(r, 20)) })
    expect(screen.getByText('Alpha!', { selector: '.task-title' })).toBeInTheDocument()
    await act(async () => { land({ ...alpha, summary: 'Alpha!', notify_minutes_before: 30 }) })
    await waitFor(() => expect(paneTitle()).not.toHaveAttribute('readonly'))
    expect(screen.getByText('Alpha!', { selector: '.task-title' })).toBeInTheDocument()
  })

  it('reads clean in the pane once the reminder write has landed', async () => {
    let land: (t: Task) => void = () => {}
    m.setTaskReminder.mockImplementation(() => new Promise<Task>((res) => { land = res }))
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.selectOptions(reminderField(), '30')
    await user.click(saveBtn())
    await waitFor(() => expect(m.setTaskReminder).toHaveBeenCalledWith('l1', 'a1', 30))
    expect(paneTitle()).toHaveAttribute('readonly')
    await act(async () => { land({ ...alpha, notify_minutes_before: 30 }) })
    await waitFor(() => expect(paneTitle()).not.toHaveAttribute('readonly'))
    expect(reminderField()).toHaveValue('30')
    expect(saveBtn()).toHaveAttribute('aria-disabled', 'true')
    expect(m.patchTask).not.toHaveBeenCalled()
    await user.click(screen.getByText('Bravo'))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    await waitFor(() => expect(paneTitle()).toHaveValue('Bravo'))
  })
})

describe('<TasksView> split: switching rows', () => {
  it('asks first when the open task holds unsaved input', async () => {
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.type(paneTitle()!, ' typed')
    await user.click(screen.getByText('Bravo'))
    const ask = await screen.findByRole('alertdialog', { name: 'Discard changes?' })
    await user.click(within(ask).getByRole('button', { name: 'Keep editing' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(document.activeElement).toBe(paneTitle())
    expect(paneTitle()).toHaveValue('Alpha typed')

    await user.click(screen.getByText('Bravo'))
    await user.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Discard' }))
    await waitFor(() => expect(paneTitle()).toHaveValue('Bravo'))
    expect(rowBody('Bravo')).toHaveAttribute('aria-current', 'true')
    expect(m.patchTask).not.toHaveBeenCalled()
  })

  it('switches at once when nothing is unsaved', async () => {
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.click(screen.getByText('Bravo'))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    await waitFor(() => expect(paneTitle()).toHaveValue('Bravo'))
  })
})

describe('<TasksView> split: actions that close it', () => {
  it('closes on Park, with focus on a row', async () => {
    m.park.mockResolvedValue({ ...alpha, parked: true, parked_at: '2026-09-01T10:00:00Z' })
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.click(within(detailEl()!).getByRole('button', { name: 'Park it' }))
    await waitFor(() => expect(detailEl()).toBeNull())
    expect(document.querySelector('.task-pane-blank')).not.toBeNull()
    focusLanded()
  })

  it('closes on Delete, with focus on a row', async () => {
    m.deleteTask.mockResolvedValue(null)
    const { user } = setup()
    await openRow(user, 'Bravo')
    await user.click(within(detailEl()!).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(detailEl()).toBeNull())
    expect(screen.queryByText('Bravo')).not.toBeInTheDocument()
    focusLanded()
    // The row now where the deleted one was.
    expect(document.activeElement).toBe(rowBody('Charlie'))
  })

  it("closes on Won't do, with focus on a row", async () => {
    m.patchTask.mockResolvedValue({ ...alpha, cancelled: true, status: 'CANCELLED' })
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.click(within(detailEl()!).getByRole('button', { name: /Won.t do/ }))
    await waitFor(() => expect(detailEl()).toBeNull())
    expect(m.patchTask).toHaveBeenCalledWith('l1', 'a1', { status: 'CANCELLED' })
    focusLanded()
  })

  it('follows a move to another list, and writes there afterwards', async () => {
    m.moveTask.mockResolvedValue({ ...alpha, list: 'l2', href: '/l2/a1.ics' })
    m.patchTask.mockResolvedValue({ ...alpha, list: 'l2', summary: 'Alpha moved' })
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.selectOptions(within(detailEl()!).getByLabelText('List'), 'l2')
    await user.click(saveBtn())
    await waitFor(() => expect(m.moveTask).toHaveBeenCalledWith('l1', 'a1', 'l2'))
    await waitFor(() => expect(within(detailEl()!).getByLabelText('List')).toHaveValue('l2'))
    expect(paneTitle()).toHaveValue('Alpha')
    expect(rowBody('Alpha')).toHaveAttribute('aria-current', 'true')
    expect(m.patchTask).not.toHaveBeenCalled()
    // The next write goes to the list the task is in now.
    await user.clear(paneTitle()!)
    await user.type(paneTitle()!, 'Alpha moved')
    await user.click(saveBtn())
    await waitFor(() => expect(m.patchTask).toHaveBeenCalledWith('l2', 'a1', { summary: 'Alpha moved' }))
  })

  it('takes no input during a move, and shows the moved task clean once it has landed', async () => {
    let land: (t: Task) => void = () => {}
    m.moveTask.mockImplementation(() => new Promise<Task>((res) => { land = res }))
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.selectOptions(within(detailEl()!).getByLabelText('List'), 'l2')
    await user.click(saveBtn())
    await waitFor(() => expect(m.moveTask).toHaveBeenCalledWith('l1', 'a1', 'l2'))
    await user.type(within(detailEl()!).getByLabelText('Notes'), 'typed in flight')
    expect(within(detailEl()!).getByLabelText('Notes')).toHaveValue('')
    await act(async () => { land({ ...alpha, list: 'l2', href: '/l2/a1.ics' }) })
    await waitFor(() => expect(paneTitle()).not.toHaveAttribute('readonly'))
    expect(within(detailEl()!).getByLabelText('List')).toHaveValue('l2')
    expect(paneTitle()).toHaveValue('Alpha')
    expect(within(detailEl()!).getByLabelText('Notes')).toHaveValue('')
    expect(saveBtn()).toHaveAttribute('aria-disabled', 'true')
    expect(rowBody('Alpha')).toHaveAttribute('aria-current', 'true')
    expect(m.patchTask).not.toHaveBeenCalled()
  })

  it('keeps what was typed in the modal when a move lands with the window narrow', async () => {
    let land: (t: Task) => void = () => {}
    m.moveTask.mockImplementation(() => new Promise<Task>((res) => { land = res }))
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.selectOptions(within(detailEl()!).getByLabelText('List'), 'l2')
    await user.click(saveBtn())
    await waitFor(() => expect(m.moveTask).toHaveBeenCalledWith('l1', 'a1', 'l2'))
    width(1000)
    const dialog = await screen.findByRole('dialog', { name: 'Task' })
    await user.type(within(dialog).getByLabelText('Notes'), 'typed in the modal')
    await act(async () => { land({ ...alpha, list: 'l2', href: '/l2/a1.ics' }) })
    await act(async () => { await new Promise((r) => setTimeout(r, 30)) })
    // The modal under the task's new key.
    const moved = screen.getByRole('dialog', { name: 'Task' })
    expect(moved).not.toBe(dialog)
    expect(within(moved).getByLabelText('Notes')).toHaveValue('typed in the modal')
  })

  it('shows a renamed task clean when a move lands with the window narrow and nothing typed', async () => {
    let land: (t: Task) => void = () => {}
    m.moveTask.mockImplementation(() => new Promise<Task>((res) => { land = res }))
    m.patchTask.mockResolvedValue({ ...alpha, summary: 'Alpha!' })
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.type(paneTitle()!, '!')
    await user.selectOptions(within(detailEl()!).getByLabelText('List'), 'l2')
    await user.click(saveBtn())
    await waitFor(() => expect(m.moveTask).toHaveBeenCalledWith('l1', 'a1', 'l2'))
    width(1000)
    await screen.findByRole('dialog', { name: 'Task' })
    await act(async () => { land({ ...alpha, summary: 'Alpha!', list: 'l2', href: '/l2/a1.ics' }) })
    await act(async () => { await new Promise((r) => setTimeout(r, 30)) })
    width(1440)
    await waitFor(() => expect(detailEl()).not.toBeNull())
    expect(paneTitle()).toHaveValue('Alpha!')
    expect(within(detailEl()!).getByLabelText('List')).toHaveValue('l2')
    expect(saveBtn()).toHaveAttribute('aria-disabled', 'true')
    await user.click(screen.getByText('Bravo'))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    await waitFor(() => expect(paneTitle()).toHaveValue('Bravo'))
  })

  // The draft carries the rebase it has applied. A crossing after a save has
  // landed must not apply that rebase a second time: the second pass would
  // carry an untouched title forward onto whatever the row says by then.
  it('does not re-apply a landed save when the window narrows later', async () => {
    m.patchTask.mockResolvedValue({ ...alpha, summary: 'Alpha!' })
    const { user, bumpRev } = setup()
    await openRow(user, 'Alpha')
    await user.type(paneTitle()!, '!')
    await user.click(saveBtn())
    await waitFor(() => expect(paneTitle()).not.toHaveAttribute('readonly'))
    m.tasks.mockImplementation(async (id: string) =>
      (id === 'l1' ? [{ ...alpha, summary: 'Alpha remote' }, bravo, charlie] : []))
    bumpRev(1)
    await screen.findByText('Alpha remote', { selector: '.task-title' })
    width(1000)
    const dialog = await screen.findByRole('dialog', { name: 'Task' })
    expect(within(dialog).getByLabelText('Title')).toHaveValue('Alpha!')
    width(1440)
    await waitFor(() => expect(detailEl()).not.toBeNull())
    expect(paneTitle()).toHaveValue('Alpha!')
  })
})

describe('<TasksView> split: Escape', () => {
  it('closes the pane from inside it, and returns focus to the row', async () => {
    const { user } = setup()
    await openRow(user, 'Bravo')
    await user.click(paneTitle()!)
    await user.keyboard('{Escape}')
    expect(detailEl()).toBeNull()
    expect(document.activeElement).toBe(rowBody('Bravo'))
  })

  it('is the composer\'s own in the composer', async () => {
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.click(screen.getByPlaceholderText('Add a task…'))
    await user.keyboard('{Escape}')
    expect(detailEl()).not.toBeNull()
  })
})

describe('<TasksView> split: ticking the open row', () => {
  // The hold's timing tokens, as TasksView.fieldnotes.test.tsx sets them.
  const TOKENS: Record<string, string> = {
    '--stagger': '60ms', '--dur-stroke': '.5s', '--dur': '.24s', '--dur-slow': '.45s',
  }
  const later = async (ms: number) => {
    for (let t = 0; t < ms; t += 50) await act(async () => { vi.advanceTimersByTime(Math.min(50, ms - t)) })
  }
  beforeEach(() => {
    document.documentElement.setAttribute('data-surface', 'app')
    vi.useFakeTimers({ shouldAdvanceTime: true })
    for (const [k, v] of Object.entries(TOKENS)) document.documentElement.style.setProperty(k, v)
    m.complete.mockImplementation(async (_l: string, uid: string, done?: boolean) => ({
      ...[alpha, bravo, charlie].find((t) => t.uid === uid)!,
      completed: done ?? true, status: (done ?? true) ? 'COMPLETED' : 'NEEDS-ACTION',
    }))
  })
  afterEach(() => {
    vi.useRealTimers()
    for (const k of Object.keys(TOKENS)) document.documentElement.style.removeProperty(k)
  })
  const tick = (title: string) => fireEvent.click(
    within(rowBody(title).closest('.task') as HTMLElement).getByRole('button', { name: 'Toggle complete' }))
  const openNow = async (title: string) => {
    fireEvent.click(await screen.findByText(title))
    await waitFor(() => expect(paneTitle()).toHaveValue(title))
  }

  it('goes back to the drawing once the row has gone', async () => {
    setup()
    await openNow('Alpha')
    tick('Alpha')
    // Held while its tick draws: still on screen, still open.
    await later(200)
    expect(detailEl()).not.toBeNull()
    await later(2000)
    expect(screen.queryByText('Alpha')).not.toBeInTheDocument()
    expect(detailEl()).toBeNull()
    expect(document.querySelector('.task-pane-drawing')).not.toBeNull()
  })

  it('goes back to the drawing for a row whose parent renders no subtasks', async () => {
    // Middle is done and completed tasks are hidden, so Leafy is a row of its
    // own at the top, though Alpha above Middle is on screen.
    const mid = task({ uid: 'm1', summary: 'Middle', parent: 'a1', completed: true, status: 'COMPLETED' })
    const leaf = task({ uid: 'l9', summary: 'Leafy', parent: 'm1' })
    m.tasks.mockImplementation(async (id: string) => (id === 'l1' ? [alpha, bravo, mid, leaf] : []))
    m.complete.mockImplementation(async () => ({ ...leaf, completed: true, status: 'COMPLETED' }))
    setup()
    await openNow('Leafy')
    tick('Leafy')
    await later(200)
    expect(detailEl()).not.toBeNull()
    await later(2000)
    expect(screen.queryByText('Leafy', { selector: '.task-title' })).not.toBeInTheDocument()
    expect(detailEl()).toBeNull()
    expect(document.querySelector('.task-pane-drawing')).not.toBeNull()
  })

  it('stays while the form holds unsaved input', async () => {
    setup()
    await openNow('Alpha')
    fireEvent.change(paneTitle()!, { target: { value: 'Alpha typed' } })
    tick('Alpha')
    await later(2200)
    expect(screen.queryByText('Alpha', { selector: '.task-title' })).not.toBeInTheDocument()
    expect(paneTitle()).toHaveValue('Alpha typed')
  })
})

describe('<TasksView> split: changing pane', () => {
  it('clears the pane when nothing is unsaved', async () => {
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.click(screen.getByRole('button', { name: /View completed/ }))
    expect(detailEl()).toBeNull()
    expect(document.querySelector('.task-pane-blank')).not.toBeNull()
    expect(document.querySelector('.content')).toHaveAttribute('data-pane', 'completed')
  })
})

describe('<TasksView> where the modal stays', () => {
  const opensModal = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(await screen.findByText('Alpha'))
    expect(await screen.findByRole('dialog', { name: 'Task' })).toBeInTheDocument()
    expect(detailEl()).toBeNull()
    expect(document.querySelector('.task-pane')).toBeNull()
  }

  it.each(['day3', 'week'] as const)('in the %s view', async (view) => {
    const { user } = setup({ view })
    await opensModal(user)
  })

  it('on a phone', async () => {
    setBreakpoint(true)
    const { user } = setup()
    await opensModal(user)
  })

  it('under Classic', async () => {
    const { user } = setup({ layout: 'classic' })
    await opensModal(user)
  })

  it('on a window under 1100', async () => {
    const { user } = setup({ w: 1000 })
    await opensModal(user)
  })
})

describe('<TasksView> split: crossing the width', () => {
  it('keeps what was typed, from the pane to the modal and back', async () => {
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.clear(paneTitle()!)
    await user.type(paneTitle()!, 'Alpha typed')
    width(1000)
    const dialog = await screen.findByRole('dialog', { name: 'Task' })
    expect(within(dialog).getByLabelText('Title')).toHaveValue('Alpha typed')
    expect(document.querySelector('#task-title')).toHaveValue('Alpha typed')
    width(1440)
    await waitFor(() => expect(paneTitle()).toHaveValue('Alpha typed'))
    noDialog()
    // Still unsaved, against the task as it was.
    expect(saveBtn()).not.toHaveAttribute('aria-disabled')
  })
})

describe('<TasksView> split: creating', () => {
  it('opens the create form over the pane, with ids of its own', async () => {
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.click(screen.getByRole('button', { name: 'New…' }))
    expect(await screen.findByRole('dialog', { name: 'Add task' })).toBeInTheDocument()
    expect(document.querySelectorAll('#task-title')).toHaveLength(1)
    expect(document.querySelectorAll('#task-pane-title')).toHaveLength(1)
  })
})

describe('<TasksView> split: Android Back', () => {
  it('asks first with unsaved input', async () => {
    const { user } = setup()
    await openRow(user, 'Alpha')
    await user.type(paneTitle()!, ' typed')
    expect(pressBack()).toBe(true)
    expect(await screen.findByRole('alertdialog', { name: 'Discard changes?' })).toBeInTheDocument()
    expect(detailEl()).not.toBeNull()
  })

  it('closes the pane with none', async () => {
    const { user } = setup()
    await openRow(user, 'Alpha')
    expect(pressBack()).toBe(true)
    await waitFor(() => expect(detailEl()).toBeNull())
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })
})

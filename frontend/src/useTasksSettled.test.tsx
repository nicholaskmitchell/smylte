import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, render, screen, waitFor } from '@testing-library/react'
import { TodayView } from './components/TodayView'
import { HomeView } from './components/HomeView'
import { DataProvider, useTaskData, type TaskData, type TasksRefresh } from './data'
import { setCacheUser } from './cache'
import { _resetTasksSettled } from './useTasksSettled'
import type { DashboardModule } from './dashboard'
import { api, AuthError, type DayEntry, type DayPlan, type List, type Task } from './api'

// The whole API module, as in every component suite here: each method becomes a
// vi.fn(), so the fan-outs and the day reads can be held open and landed in the
// order a test needs.
vi.mock('./api', async (importOriginal) => {
  const mod = await importOriginal<typeof import('./api')>()
  const mocked = Object.fromEntries(Object.keys(mod.api).map((k) => [k, vi.fn()]))
  return { ...mod, api: mocked, subscribe: vi.fn(() => () => {}) }
})

const m = vi.mocked(api)

const GONE = 'This task is no longer in your lists'

const pad = (n: number) => String(n).padStart(2, '0')
const ymd = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
const today = () => ymd(new Date())

const list: List = {
  id: 'l1', href: '/l1/', name: 'Work', is_task_list: true, is_calendar: false,
  open_count: 1, task_count: 1, event_count: 0, total: 1, color: '#D9480F',
}
const list2: List = { ...list, id: 'l2', href: '/l2/', name: 'New' }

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

const entry = (o: Partial<DayEntry> = {}): DayEntry => ({
  entry_id: 'a', day: today(), kind: 'task', list: 'l1', uid: 'u1',
  title: null, source: 'auto', position: 1,
  done_at: null, dropped_at: null, habit_id: null, estimate_minutes: null,
  rolled_to: null, worked_seconds: null, capped: null,
  created_at: '2026-08-21T08:00:00.000Z', ...o,
})

const plan = (entries: DayEntry[] = []): DayPlan => ({
  day: today(), planned: true, entries,
  capacity_minutes: null, capacity: null,
  committed_at: null, committed_over_minutes: null, shutdown_at: null, reflection: null,
})

/** A promise left in flight, and the function that lands it. */
const held = <T,>() => {
  let land: (v: T) => void = () => {}
  const promise = new Promise<T>((res) => { land = res })
  return { promise, land: (v: T) => land(v) }
}

const rowTitles = () =>
  [...document.querySelectorAll('.today-row:not(.today-sug):not(.today-habit)')]
    .map((r) => r.querySelector('.today-title')?.textContent ?? '')

/** Whether the gone text was EVER painted, not only whether it is there now: a
 *  flash between two fan-outs is the bug these tests are about. */
let sawGone = false
let watcher: MutationObserver | null = null
const watchGone = () => {
  sawGone = false
  watcher = new MutationObserver((records) => {
    for (const r of records) {
      if (r.target.textContent?.includes(GONE)) sawGone = true
      for (const n of r.addedNodes) if (n.textContent?.includes(GONE)) sawGone = true
    }
  })
  watcher.observe(document.body, { childList: true, subtree: true, characterData: true })
}
const goneSeen = () => {
  watcher?.takeRecords().forEach((r) => {
    if (r.target.textContent?.includes(GONE)) sawGone = true
  })
  return sawGone || !!document.body.textContent?.includes(GONE)
}

const wait = (ms: number) => act(async () => { await new Promise((r) => setTimeout(r, ms)) })

const today$ = (rev: number) => (
  <DataProvider rev={rev} onExpire={vi.fn()}>
    <TodayView rev={rev} onExpire={vi.fn()} />
  </DataProvider>
)

/** The provider's task data, for a test that drives it directly, and its list
 *  ids on screen. */
let data: TaskData | null = null
const Probe = () => {
  data = useTaskData()
  return <p data-testid="lists">{data.lists.map((l) => l.id).join(',')}</p>
}

beforeEach(() => {
  vi.clearAllMocks()
  setCacheUser('')
  localStorage.clear()
  _resetTasksSettled()
  m.lists.mockResolvedValue([list])
  m.tasks.mockResolvedValue([])
  m.calendars.mockResolvedValue([])
  m.events.mockResolvedValue([])
  m.openDay.mockResolvedValue(plan())
  m.day.mockResolvedValue(plan())
  m.days.mockResolvedValue([])
  m.habits.mockResolvedValue([])
  m.completedCounts.mockImplementation(async (from, to) => ({ from, to, days: {}, total: 0 }))
  m.schedulingLinks.mockResolvedValue([])
  m.schedulingBookings.mockResolvedValue([])
  watchGone()
})

afterEach(() => {
  watcher?.disconnect()
  watcher = null
})

describe('useTasksSettled', () => {
  it('waits for a fan-out issued after the ask, not one already in flight', async () => {
    // The ordering the review's probe found: a `rev` bump starts a fan-out and
    // the day read together, the day lands first naming a task the array lacks,
    // and the confirm's own fan-out replaces the one in flight. The replaced
    // one's answer is thrown away, so it says nothing about the task — counting
    // its finish as the answer painted "gone" over a task the server has.
    const inFlight = held<Task[]>()
    const asked = held<Task[]>()
    m.tasks.mockResolvedValueOnce([])
      .mockReturnValueOnce(inFlight.promise as never)
      .mockReturnValueOnce(asked.promise as never)
    const r = render(today$(0))
    await waitFor(() => expect(m.tasks).toHaveBeenCalledTimes(1))
    await wait(30)

    m.openDay.mockResolvedValue(plan([entry()]))
    r.rerender(today$(1))
    await waitFor(() => expect(m.tasks).toHaveBeenCalledTimes(3))
    expect(rowTitles()).toEqual([''])

    await act(async () => { inFlight.land([task()]) })
    await wait(20)
    expect(rowTitles()).toEqual([''])

    await act(async () => { asked.land([task()]) })
    await waitFor(() => expect(rowTitles()).toEqual(['Ship it']))
    expect(goneSeen()).toBe(false)
  })

  it('re-reads the lists when the task is in a list this tab has not seen', async () => {
    // A list created on another device while the stream was half-open: a fan-out
    // over the lists already held cannot contain its tasks, however often it runs.
    m.lists.mockResolvedValueOnce([list]).mockResolvedValue([list, list2])
    m.tasks.mockImplementation(async (id: string) => (
      id === 'l2' ? [task({ list: 'l2', uid: 'u2', summary: 'In new list', href: '/l2/u2.ics' })] : []))
    m.openDay.mockResolvedValue(plan([entry({ list: 'l2', uid: 'u2' })]))
    render(today$(0))

    await waitFor(() => expect(rowTitles()).toEqual(['In new list']))
    expect(m.lists).toHaveBeenCalledTimes(2)
    expect(goneSeen()).toBe(false)
  })

  it('asks once per missing set for the page, however often Today remounts', async () => {
    // Today unmounts on every tab switch, and a day keeps a task that really was
    // deleted by design: remembering the ask in the view refetched every list
    // on every visit.
    m.openDay.mockResolvedValue(plan([entry()]))
    const r = render(today$(0))
    expect(await screen.findByText(GONE)).toBeInTheDocument()
    expect(m.tasks).toHaveBeenCalledTimes(2)

    for (let i = 0; i < 3; i++) {
      r.rerender(<DataProvider rev={0} onExpire={vi.fn()}><div /></DataProvider>)
      r.rerender(today$(0))
      expect(await screen.findByText(GONE)).toBeInTheDocument()
      await wait(20)
    }
    expect(m.tasks).toHaveBeenCalledTimes(2)
  })

  it("holds Home's plan module back the same way", async () => {
    // The dashboard shows the same day rows, and read `loaded` alone.
    const PLAN: DashboardModule[] = [{ id: 'x', kind: 'day_plan', x: 0, y: 0, w: 6, h: 6 }]
    m.tasks.mockResolvedValueOnce([]).mockResolvedValue([task()])
    m.day.mockResolvedValue(plan([entry()]))
    render(
      <DataProvider rev={0} onExpire={vi.fn()}>
        <HomeView rev={0} onExpire={vi.fn()} layout={PLAN} onLayoutChange={vi.fn()} />
      </DataProvider>,
    )

    expect(await screen.findByText('Ship it')).toBeInTheDocument()
    expect(m.tasks).toHaveBeenCalledTimes(2)
    expect(goneSeen()).toBe(false)
  })

  it('never calls a task gone off a failed re-read of the lists, and names it after a later one', async () => {
    // The re-read is what could have found the task's list. When it fails, the
    // fan-out that answers runs over the lists this tab already had, which
    // cannot contain the task.
    m.lists.mockResolvedValueOnce([list])
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValue([list, list2])
    m.tasks.mockImplementation(async (id: string) => (
      id === 'l2' ? [task({ list: 'l2', uid: 'u2', summary: 'In new list', href: '/l2/u2.ics' })] : []))
    m.openDay.mockResolvedValue(plan([entry({ list: 'l2', uid: 'u2' })]))
    const r = render(today$(0))
    await waitFor(() => expect(m.lists).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(m.tasks).toHaveBeenCalledTimes(2))
    await wait(30)
    expect(rowTitles()).toEqual([''])
    expect(goneSeen()).toBe(false)

    r.rerender(today$(1))
    await waitFor(() => expect(rowTitles()).toEqual(['In new list']))
    expect(goneSeen()).toBe(false)
  })

  it('names a task gone once a later read of the lists brings its list', async () => {
    // The task really was deleted. The re-read that could have found its list
    // fails, so the row waits; the `rev` that brings the list asks again, and
    // that fan-out, over a list that holds no such task, is the answer.
    m.lists.mockResolvedValueOnce([list])
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValue([list, list2])
    m.openDay.mockResolvedValue(plan([entry({ list: 'l2', uid: 'u2' })]))
    const r = render(today$(0))
    await waitFor(() => expect(m.lists).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(m.tasks).toHaveBeenCalledTimes(2))
    await wait(30)
    expect(rowTitles()).toEqual([''])
    expect(goneSeen()).toBe(false)

    r.rerender(today$(1))
    expect(await screen.findByText(GONE)).toBeInTheDocument()
  })

  it('answers the ask when a write drops the fan-out that would have', async () => {
    // The write invalidates the confirm's fan-out, and nothing newer starts:
    // that fan-out still answers, or the row would stay blank for good.
    const asked = held<Task[]>()
    m.tasks.mockResolvedValueOnce([]).mockReturnValueOnce(asked.promise as never)
    m.createTask.mockResolvedValue(task({ uid: 'n1', summary: 'Written meanwhile' }))
    m.openDay.mockResolvedValue(plan([entry()]))
    render(
      <DataProvider rev={0} onExpire={vi.fn()}>
        <Probe />
        <TodayView rev={0} onExpire={vi.fn()} />
      </DataProvider>,
    )
    await waitFor(() => expect(m.tasks).toHaveBeenCalledTimes(2))
    await act(async () => { await data!.create('l1', { summary: 'Written meanwhile' }) })
    expect(m.createTask).toHaveBeenCalledTimes(1)
    await act(async () => { asked.land([]) })
    expect(await screen.findByText(GONE)).toBeInTheDocument()
  })

  it('asks again after a sign-out that came in the middle of an ask', async () => {
    // The flush on sign-out answers nothing about the tasks.
    const asked = held<Task[]>()
    m.tasks.mockResolvedValueOnce([]).mockReturnValueOnce(asked.promise as never)
    m.openDay.mockResolvedValue(plan([entry()]))
    const r = render(today$(0))
    await waitFor(() => expect(m.tasks).toHaveBeenCalledTimes(2))
    // Signed out: the login card instead of the shell.
    r.rerender(<DataProvider rev={0} onExpire={vi.fn()} enabled={false}><div /></DataProvider>)
    await wait(20)
    r.rerender(today$(0))
    // The fan-out for signing in, and the ask's own.
    await waitFor(() => expect(m.tasks).toHaveBeenCalledTimes(4))
    expect(await screen.findByText(GONE)).toBeInTheDocument()
    await wait(30)
    expect(m.tasks).toHaveBeenCalledTimes(4)
  })

  it('takes a session that expired during the ask for no answer', async () => {
    // The ask's fan-out met an AuthError and read no tasks. Counted as the
    // answer, the row read gone on signing in again, until the fresh fan-out
    // landed.
    let expire: (e: Error) => void = () => {}
    const asked = new Promise<Task[]>((_, rej) => { expire = rej })
    m.tasks.mockResolvedValueOnce([]).mockReturnValueOnce(asked as never)
    m.openDay.mockResolvedValue(plan([entry()]))
    const r = render(today$(0))
    await waitFor(() => expect(m.tasks).toHaveBeenCalledTimes(2))
    await act(async () => { expire(new AuthError('expired')) })
    await wait(10)
    // Signed out, and the same user signs in again.
    r.rerender(<DataProvider rev={0} onExpire={vi.fn()} enabled={false}><div /></DataProvider>)
    await wait(20)
    const fresh = held<Task[]>()
    m.tasks.mockReturnValueOnce(fresh.promise as never).mockResolvedValue([task()])
    r.rerender(today$(0))
    await wait(30)
    await act(async () => { fresh.land([task()]) })
    await waitFor(() => expect(rowTitles()).toEqual(['Ship it']))
    expect(goneSeen()).toBe(false)
  })
})

describe('refreshTasks', () => {
  it.each([
    ['rejected', () => m.lists.mockRejectedValueOnce(new Error('offline'))],
    ['not a list', () => m.lists.mockResolvedValueOnce({ detail: 'junk' } as never)],
  ] as const)('answers a request whose re-read of the lists was %s, and says so', async (_, fail) => {
    m.lists.mockResolvedValueOnce([list])
    fail()
    render(<DataProvider rev={0} onExpire={vi.fn()}><Probe /></DataProvider>)
    await waitFor(() => expect(m.tasks).toHaveBeenCalledTimes(1))
    let got: TasksRefresh | null = null
    await act(async () => { void data!.refreshTasks({ lists: true }).then((x) => { got = x }) })
    await waitFor(() => expect(got).toEqual({ listsOk: false }))
    expect(m.lists).toHaveBeenCalledTimes(2)
    expect(m.tasks).toHaveBeenCalledTimes(2)
  })

  it('says the lists were read when they were', async () => {
    render(<DataProvider rev={0} onExpire={vi.fn()}><Probe /></DataProvider>)
    await waitFor(() => expect(m.tasks).toHaveBeenCalledTimes(1))
    let got: TasksRefresh | null = null
    await act(async () => { void data!.refreshTasks({ lists: true }).then((x) => { got = x }) })
    await waitFor(() => expect(got).toEqual({ listsOk: true }))
  })

  it.each(['turned off', 'unmounted'] as const)(
    'answers a request in flight when the provider is %s, as aborted', async (how) => {
      const inFlight = held<Task[]>()
      m.tasks.mockResolvedValueOnce([]).mockReturnValueOnce(inFlight.promise as never)
      const r = render(<DataProvider rev={0} onExpire={vi.fn()}><Probe /></DataProvider>)
      await waitFor(() => expect(m.tasks).toHaveBeenCalledTimes(1))
      let got: TasksRefresh | null = null
      await act(async () => { void data!.refreshTasks().then((x) => { got = x }) })
      await waitFor(() => expect(m.tasks).toHaveBeenCalledTimes(2))
      expect(got).toBeNull()
      if (how === 'turned off') {
        r.rerender(<DataProvider rev={0} onExpire={vi.fn()} enabled={false}><Probe /></DataProvider>)
      } else r.unmount()
      await waitFor(() => expect(got).toEqual({ listsOk: false, aborted: true }))
    })

  it('keeps the newer of two overlapping lists reads', async () => {
    // A requested re-read overlaps a `rev` read in the wake sequence; the older
    // landing last must not put back the lists the newer one replaced.
    const older = held<List[]>()
    m.lists.mockReturnValueOnce(older.promise as never).mockResolvedValueOnce([list, list2])
    const r = render(<DataProvider rev={0} onExpire={vi.fn()}><Probe /></DataProvider>)
    await waitFor(() => expect(m.lists).toHaveBeenCalledTimes(1))
    r.rerender(<DataProvider rev={1} onExpire={vi.fn()}><Probe /></DataProvider>)
    await waitFor(() => expect(screen.getByTestId('lists')).toHaveTextContent('l1,l2'))
    await act(async () => { older.land([list]) })
    await wait(20)
    expect(screen.getByTestId('lists')).toHaveTextContent('l1,l2')
  })
})

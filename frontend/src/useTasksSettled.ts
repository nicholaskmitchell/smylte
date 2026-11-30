// Whether a day row's task title may be resolved yet.
//
// The day is read fresh, but the task array can be from before the machine
// slept: a task created elsewhere since then is named by the day and missing
// from the array, and "no longer in your lists" said off that absence is a
// confident lie about a task the server still has. So before a row is called
// gone, the server is asked once more — the tasks, and the lists too when the
// row's list is one this tab has never seen — and the row waits, with the empty
// title it already shows before the tasks land, until that answer is in.
//
// Today and the dashboard's plan module show the same rows and share this, so
// the two cannot read one entry two ways. The memory of what was asked is kept
// here, in module scope, rather than in either view: both unmount on every tab
// switch, and a day carrying a task that really was deleted (kept on the day
// by design) must not refetch every list on every visit.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { DayEntry } from './api'
import { lastCacheUser } from './cache'
import { useTaskData } from './data'

/** Each missing set asked about this page lifetime, by `askKey`. */
const asked = new Map<string, 'asking' | 'done'>()
const listeners = new Set<() => void>()
let version = 0

const changed = () => {
  version += 1
  for (const fn of listeners) fn()
}

/** (list, uid), the identity a day entry joins its task on. */
const memberOf = (list: string | null, uid: string) => `${list ?? ''}\u0000${uid}`
const askKey = (user: string, members: string[]) => JSON.stringify([user, members])

/** Tests only: forget every set asked about, so a suite starts from a fresh page. */
export function _resetTasksSettled(): void {
  asked.clear()
  changed()
}

/**
 * For each entry, whether its title may now be resolved — either as its task,
 * or as "no longer in your lists".
 *
 * A task entry whose task is missing settles once a `refreshTasks` started for a
 * set containing it has answered, asked at most once per (user, missing set) per
 * page; never, while its list is among the ones that failed to load, because a
 * list that did not answer says nothing about its tasks. A request flushed by a
 * sign-out, or one whose lists read failed while an entry's list is unknown, is
 * no answer, and the set is asked about again. Every other entry is settled as
 * soon as the tasks have loaded.
 */
export function useTasksSettled(entries: DayEntry[] | null): (e: DayEntry) => boolean {
  const { lists, tasks, loaded, taskListsFailed, refreshTasks } = useTaskData()
  // Told of every answer through ordinary state rather than
  // `useSyncExternalStore`, whose forced synchronous render would paint the
  // answer before the fan-out's own `setTasks`, batched in the same tick, had
  // landed: the row read "gone" for one frame over the task that answered it.
  const [v, setV] = useState(version)
  useEffect(() => {
    const fn = () => setV(version)
    listeners.add(fn)
    fn()
    return () => { listeners.delete(fn) }
  }, [])
  const user = lastCacheUser()

  const present = useMemo(() => new Set(tasks.map((t) => memberOf(t.list, t.uid))), [tasks])
  const isMissing = useCallback(
    (e: DayEntry) => e.kind === 'task' && !!e.uid && !e.dropped_at
      && !present.has(memberOf(e.list, e.uid)),
    [present])

  const missing = useMemo(
    () => (entries ?? []).filter(isMissing), [entries, isMissing])
  const members = useMemo(
    () => [...new Set(missing.map((e) => memberOf(e.list, e.uid!)))].sort(), [missing])
  const key = members.length ? askKey(user, members) : ''
  // A list this tab has never seen cannot be in the fan-out at all, so asking
  // for the tasks again would only repeat the answer that lacked it.
  const unknownList = useMemo(() => {
    const ids = new Set(lists.map((l) => l.id))
    return missing.some((e) => !e.list || !ids.has(e.list))
  }, [missing, lists])
  // The lists as they are when an answer lands, and the set of their ids, which
  // asks again about a set left unanswered once the known lists change.
  const listsNow = useRef(lists)
  listsNow.current = lists
  const listIds = useMemo(() => lists.map((l) => l.id).sort().join(','), [lists])

  // Two answers are not answers. A sign-out flushed the ask (`aborted`), so it is
  // asked again on the next visit. A failed lists read left an entry's list
  // unknown, and a fan-out that could not contain its task says nothing about
  // it; the set then waits for the known lists to change (a later `rev`, a wake),
  // or for the next visit, and asks again.
  useEffect(() => {
    if (!loaded || !key || asked.has(key)) return
    asked.set(key, 'asking')
    const set = missing
    void refreshTasks({ lists: unknownList }).then((r) => {
      const ids = new Set(listsNow.current.map((l) => l.id))
      if (r.aborted || (!r.listsOk && set.some((e) => !e.list || !ids.has(e.list)))) {
        asked.delete(key)
      } else asked.set(key, 'done')
      changed()
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loaded, key, listIds])

  // Every member of every set already answered for this user. A row stays
  // settled once its set is answered, even while a larger set it is now part
  // of is being asked about.
  const confirmed = useMemo(() => {
    const out = new Set<string>()
    for (const [k, state] of asked) {
      if (state !== 'done') continue
      const [who, ms] = JSON.parse(k) as [string, string[]]
      if (who === user) for (const m of ms) out.add(m)
    }
    return out
    // `v` is the store's version: `asked` is mutated in place.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [v, user])
  const failed = useMemo(() => new Set(taskListsFailed), [taskListsFailed])

  return useCallback((e: DayEntry) => {
    if (!loaded) return false
    if (!isMissing(e)) return true
    if (e.list && failed.has(e.list)) return false
    return confirmed.has(memberOf(e.list, e.uid!))
  }, [loaded, isMissing, failed, confirmed])
}

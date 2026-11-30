import {
  useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState,
  type CSSProperties, type KeyboardEvent, type RefObject,
} from 'react'
import { api, uidFor, uidCandidatesFor, type CreateTaskBody, type List, type Task, type TaskGroup, type TasksViewMode } from '../api'
import { useTaskData } from '../data'
import {
  addDays, cssColor, dayKey, isOverdue, makeGuard, movedFrom, slippedFrom, toLocalInput, ymd,
} from '../util'
import { fmtClock, fmtDue, inputLang } from '../time'
import { sortByCompletion, sortTasks, taskKey } from '../order'
import { useTimeFormat } from '../timeformat'
import { useFieldNotes, useIsMobile, useMinWidth, useSegmentThumb, useToday } from '../hooks'
import { tickExit } from '../motion'
import { NavCollections, useEmbeddedCollections, useShell } from '../shell'
import { AddMultipleModal } from './AddMultipleModal'
import { WasDue } from './WasDue'
import { dateOut, TaskModal, type TaskDraft } from './TaskModal'
import { TaskPane } from './TaskPane'
import { PaneDivider } from './PaneDivider'
import { Hint } from './Hint'
import { askDiscard } from '../layers'
import { SPLIT_MIN, useSplit } from '../split'
import { Sidebar } from './Sidebar'
import { SuggestionsPane } from './SuggestionsPane'
import { CheckInk, IconInk, StrikeInk, TabInk } from './Marks'
import { ViewDrawing } from './DayDrawing'
import { EMPTY_DAY } from '../drawing'
import { useMailSuggestions } from '../mail'
import { useI18n } from '../i18n'
import { useT } from '../i18n'
import { InkSelect } from './InkSelect'

// Catalogue keys for the labels, like `TAB_LABELS` — the pairing of mode to
// label is data, and data in this repo holds identities rather than text.
const VIEWS: ReadonlyArray<readonly [TasksViewMode, string]> = [
  ['list', 'tasks.view.list'], ['day3', 'tasks.view.day3'], ['week', 'tasks.view.week'],
]

/** Drag-to-reorder wiring, threaded to every row of the list view — top-level
 *  rows and subtasks alike.
 *  `onOver(null, from)` clears the highlight only if `from` still owns it, so a
 *  dragleave firing after the next row's dragenter doesn't blank it. */
interface ReorderDrag {
  /** `taskKey`s, not bare uids. The same uid legitimately lives in two lists,
   *  and every one of these was a bare uid: `orderIndex` did
   *  `findIndex(t => t.uid === uid)` over ALL tasks and `dropOnDay` did
   *  `tasks.find(x => x.uid === dragUid)`, both first-wins — so dragging the
   *  Home copy reordered, or rescheduled, the Work one. On a real CalDAV
   *  write. */
  uid: string | null
  /** WHICH RUN THE CARRIED ROW BELONGS TO: `''` for the pane's top-level rows,
   *  else the `taskKey` of the parent it renders under.
   *
   *  A drop is accepted only inside the same run, and that is the whole of what
   *  keeps subtask dragging honest. Ordering is one gesture and re-parenting is
   *  another; letting a subtask land on a top-level row would have to mean one
   *  of them, and whichever it meant the other would be a silent accident — a
   *  RELATED-TO rewritten by a drag, or a write that reorders the account and
   *  changes nothing anyone can see, since the row still renders under the
   *  parent it still points at. */
  group: string
  over: string | null
  /** Which side of `over` the row will land on. The insert is deliberate —
   *  `reorder` reads the target index BEFORE removing the dragged row, so a
   *  downward drop lands AFTER the target — but the indicator drew on top
   *  regardless, so every downward drag pointed one row from where it went. */
  below: boolean
  onStart: (uid: string | null, group?: string) => void
  onOver: (uid: string | null, from?: string) => void
  onDrop: (target: string) => void
}

/** Done or won't-do — both take a task out of the active list. */
const isDone = (t: Task) => t.completed || t.cancelled

/** Set aside without being finished. NOT `isDone`, and keeping them apart is
 *  the whole discipline of this state: a parked task must never be counted,
 *  reported or drawn as work that got done. What it shares with a done task is
 *  only that neither belongs in the active list — which is `isHidden` below. */
const isParked = (t: Task) => t.parked

/** Whatever the active list should not show: finished, declined, or set aside.
 *  The three are different answers and the pane says which is which; this is
 *  the one question that treats them alike. */
const isHidden = (t: Task) => isDone(t) || isParked(t)

/**
 * A row ticked here under Field notes, kept where it was while its tick and
 * strike draw (`ink`), then while it fades and folds away (`leave`). Without
 * this the tick took the row out of the pane in the same render, so neither mark
 * was ever seen: Today keeps a ticked row, and this pane does not.
 *
 * `watch` is an open ancestor of a row ticked here. The server closes a parent
 * whose last open subtask was just ticked (`auto_close_parents`), and the close
 * reaches this pane on the next fetch; a watched parent that arrives finished
 * draws its own tick and strike, then leaves with its subtasks, instead of
 * vanishing under the strike still drawing on its child.
 *
 * `until` is a `performance.now()` deadline for the phase; `ink` and `leave` are
 * the two durations read from the tokens when the row was ticked (`tickExit`).
 */
type Hold = { phase: 'watch' | 'ink' | 'leave'; until: number; ink: number; leave: number }
const NO_HOLDS: ReadonlyMap<string, Hold> = new Map()
/** How long an ancestor is watched for the server's close. It costs nothing
 *  while the parent stays open, so it is generous: a slow round trip and the
 *  fetch after it, not a guess at a fast one. */
const WATCH_MS = 10_000

/** The holds once the clock reaches `due`: an inked row starts to leave, and a
 *  row that has left, or a watch that saw nothing, is let go. `due` is the
 *  deadline the timer was set for, so the entry it was set for always moves even
 *  if the clock reads a hair early. */
function advanceHolds(prev: ReadonlyMap<string, Hold>, due: number): ReadonlyMap<string, Hold> {
  const at = Math.max(performance.now(), due)
  let next: Map<string, Hold> | null = null
  for (const [key, h] of prev) {
    if (h.until > at) continue
    next ??= new Map(prev)
    if (h.phase === 'ink' && h.leave > 0) next.set(key, { ...h, phase: 'leave', until: at + h.leave })
    else next.delete(key)
  }
  return next ?? prev
}

/** The shape a bare client_id has, matching the backend's `_CLIENT_ID_RE`.
 *  Only a `parent` looking exactly like this is a candidate for the legacy
 *  reinterpretation below — a real uid always carries a `@…` suffix. */
const LEGACY_PARENT = /^[0-9a-f]{16,64}$/

/** A parent's subtask tally, or null when it has none to show. */
type Progress = { total: number; done: number } | null

export function TasksView({ onExpire, view, onView, sideCollapsed, onToggleSide,
  hiddenLists, onHiddenListsChange, groups, onGroupsChange,
  collapsedGroups, onCollapsedGroupsChange,
  collapsedTasks, onCollapsedTasksChange, showCompleted, mailRev, ask, onAskHandled }: {
  onExpire: () => void
  view: TasksViewMode; onView: (v: TasksViewMode) => void
  sideCollapsed: boolean; onToggleSide: () => void
  hiddenLists: string[]; onHiddenListsChange: (next: string[]) => void
  groups: TaskGroup[]; onGroupsChange: (next: TaskGroup[]) => void
  collapsedGroups: string[]; onCollapsedGroupsChange: (next: string[]) => void
  collapsedTasks: string[]; onCollapsedTasksChange: (next: string[]) => void
  showCompleted: boolean
  /** Bumped by App on every `mail_updated` event; the Suggested pane re-reads
   *  on it. */
  mailRev?: number
  /** A pane Home asks to land on. Acted on once, then `onAskHandled` clears it
   *  so a later visit to this tab opens where the owner left it. */
  ask?: 'suggested' | null
  onAskHandled?: () => void
}) {
  const { locale, t: tr } = useI18n()
  const fieldNotes = useFieldNotes()
  const guard = makeGuard(onExpire)
  const sug = useMailSuggestions(mailRev ?? 0, onExpire)
  const embedded = useEmbeddedCollections()
  const { layout } = useShell()
  // Lists, tasks and every write against them live above the tab strip, so
  // switching away and back neither drops them nor refetches from empty — and
  // Home reads the same copy rather than fanning out a second one.
  const {
    lists, serverOrderedLists, tasks, listsLoaded, listsOk, loaded, setLists,
    create, createMany, addSub, toggle, remove, saveDetail, setReminder, park,
    forgetOriginalDue, setDeadlineMoved, moveTask, reorder,
    taskListErrors, reloadTasks,
  } = useTaskData()
  // The open task, by key, and the row as it was when it opened. The editor is
  // handed the live row (`shown`, below), so a refetch or a write reaches it;
  // `snap` is only what is left when the row has never been seen live.
  const [detail, setDetail] = useState<{ key: string; snap: Task } | null>(null)
  // The row the editor's "Add subtask" asked for (Field notes): its TaskGroup
  // opens the inline field the row's own "+ sub" opens, then clears this.
  const [subFor, setSubFor] = useState<string | null>(null)
  // The two create surfaces, both null when closed. `adding` is the single-task
  // form; `bulk` is the multi-row composer. Each carries the list and the title
  // typed into quick-add, so text moves between them instead of being lost.
  const [adding, setAdding] = useState<{ listId: string; summary: string } | null>(null)
  const [bulk, setBulk] = useState<{ listId: string; summary: string } | null>(null)
  // A transient browsing mode (not persisted): the sidebar's "View completed"
  // button flips this to show a dedicated pane of just the completed tasks,
  // regardless of the show-completed setting.
  const [completedOnly, setCompletedOnly] = useState(false)
  // The same for parked work — its own pane rather than a mode inside the one
  // above, because "finished" and "set aside" are the two answers this whole
  // state exists to keep apart. Transient too: which pane is open is a place
  // the owner is standing, not a preference worth following them around.
  const [parkedOnly, setParkedOnly] = useState(false)
  // And the third: what the email reader proposes and the owner has not yet
  // approved. Transient for the same reason, and exclusive with the other two.
  const [suggestedWanted, setSuggestedWanted] = useState(false)
  // Wanted AND still offered. The footer button disappears when email reading
  // is switched off and nothing is waiting, and a pane whose way back has gone
  // would be a dead end, so the pane gives way to the lists instead.
  const suggestedOnly = suggestedWanted && (sug.enabled || sug.items.length > 0)
  // The same three changes the sidebar's toggle makes, made on Home's behalf.
  useEffect(() => {
    if (ask !== 'suggested') return
    setSuggestedWanted(true); setCompletedOnly(false); setParkedOnly(false)
    onAskHandled?.()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ask])
  // One at a time. Both on would leave two headings and two counts describing
  // one list, and the pane below can only be one of them.
  const showCompletedPane = completedOnly && !parkedOnly
  const viewTabsRef = useRef<HTMLDivElement>(null)
  useSegmentThumb(viewTabsRef, Math.max(0, VIEWS.findIndex(([v]) => v === view)),
    !completedOnly && !parkedOnly && !suggestedOnly)
  // Multi-day views window from here: day3 starts on the anchor day itself,
  // week snaps to the anchor's Sunday (same week start as the calendar grid).
  const [anchor, setAnchor] = useState(() => new Date())

  // The Tasks view always merges every list into one pane, colored by list, with
  // per-list visibility toggles in the sidebar — the tasks analogue of the
  // calendar's multi-calendar grid. Every list shows until the user hides it;
  // toggling one off is an instant client-side filter (no refetch).
  const hiddenSet = useMemo(() => new Set(hiddenLists), [hiddenLists])
  const visibleLists = useMemo(() => lists.filter((l) => !hiddenSet.has(l.id)), [lists, hiddenSet])
  // Indexed once, not re-scanned per row. This view fetches every list with
  // include_done=true, so `tasks` holds every completed task the account has
  // ever had — a linear `lists.find` per rendered row made the cost grow with
  // total history rather than with what is on screen.
  // Sanitised as it is indexed: `color` is whatever another CalDAV client wrote
  // into the collection's calendar-color, and it goes into an inline style.
  const colorByList = useMemo(
    () => new Map(lists.map((l) => [l.id, cssColor(l.color)] as const)), [lists])
  const colorOf = useCallback((listId: string) => colorByList.get(listId) ?? null, [colorByList])

  // Prune settings that reference lists (or groups) that no longer exist, so a
  // deletion here or in another CalDAV client doesn't leave the blob accreting
  // stale ids. Gated on a real fetch having landed: the initial empty state
  // must not wipe prefs before the lists arrive, and neither must the cached
  // seed, which is a snapshot that may predate a list created elsewhere.
  useEffect(() => {
    // `listsOk`, not `listsLoaded`: the latter is true even when the fetch
    // FAILED, so this pruned against whatever the stale disk cache held and then
    // wrote the pruned blob back — a transient 500 at startup silently and
    // permanently discarded the user's groups.
    if (!listsOk || !lists.length) return
    const ids = new Set(lists.map((l) => l.id))
    const keptHidden = hiddenLists.filter((id) => ids.has(id))
    if (keptHidden.length !== hiddenLists.length) onHiddenListsChange(keptHidden)
    let changed = false
    const prunedGroups = groups.map((g) => {
      const kept = g.lists.filter((id) => ids.has(id))
      if (kept.length !== g.lists.length) changed = true
      return { ...g, lists: kept }
    })
    if (changed) onGroupsChange(prunedGroups)
    const gids = new Set(groups.map((g) => g.id))
    const keptCollapsed = collapsedGroups.filter((id) => gids.has(id))
    if (keptCollapsed.length !== collapsedGroups.length) onCollapsedGroupsChange(keptCollapsed)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lists, listsOk])

  // A one-line convenience over the shared create; day columns pass a due.
  const addTask = (listId: string, summary: string, due?: string) =>
    create(listId, due ? { summary, due } : { summary })

  // List-view drag-to-reorder. Only the list view: the day columns already own
  // the drag gesture for rescheduling (`dragUid`/`dropOnDay` below), and one
  // gesture cannot mean two things.
  //
  // The object itself is built further down, once `active` and `kidRows` — the
  // two things a run can be — exist. Only the state lives here.
  const [orderUid, setOrderUid] = useState<string | null>(null)
  const [orderGroup, setOrderGroup] = useState('')
  const [orderOver, setOrderOver] = useState<string | null>(null)
  // Day-column drag: dropping a card on a column reschedules it to that day.
  // A timed due keeps its local time-of-day; an all-day due stays all-day.
  const [dragUid, setDragUid] = useState<string | null>(null)
  // Rows ticked a moment ago and still on their way out (see `Hold`).
  const [holds, setHolds] = useState<ReadonlyMap<string, Hold>>(NO_HOLDS)
  const dropOnDay = (key: string) => {
    const t = tasks.find((x) => taskKey(x) === dragUid)
    setDragUid(null)
    if (!t) return
    if (t.due && dayKey(t.due) === key) return
    const timed = !!t.due && t.due.includes('T') && !t.due_is_date
    // Through dateOut, not a raw wall-clock string: when the DUE another CalDAV
    // client wrote is zone-anchored, sending a naive value strips its TZID and
    // moves the deadline (the backend only re-expresses a value in the original
    // zone when the incoming one is itself aware). Same reason the editor uses it.
    saveDetail(t, {
      due: timed ? dateOut(key, toLocalInput(t.due!).slice(11, 16), t.due) : key,
    })
  }

  const listApi = {
    create: (name: string, color?: string | null) => guard(() => api.createList(name, color)),
    update: (id: string, body: { name?: string; color?: string | null }) =>
      guard(() => api.updateList(id, body)),
    remove: (id: string) => guard(() => api.deleteList(id)),
    reorder: (ids: string[]) => guard(() => api.reorderLists(ids)),
  }

  // Keep every fetched list in `tasks` and drop hidden ones here, so toggling a
  // list is an instant client-side filter (no refetch).
  const shownTasks = tasks.filter((t) => !hiddenSet.has(t.list))

  // One pass over every fetched task resolves both questions the rows below
  // ask: which parent a subtask really belongs to, and which children a parent
  // really has. Built from `tasks`, not `shownTasks` — hiding a list is a
  // display choice and must not change what a task's parent *is*.
  //
  // Two rules decide a match, and both mirror the server so the counts agree
  // with it exactly:
  //
  //  - The parent must sit in the same list. `_children_map` groups within one
  //    collection, so a RELATED-TO pointing across lists counts for nothing
  //    there and must count for nothing here.
  //  - A `parent` with exactly the shape of a client_id (the backend's
  //    _CLIENT_ID_RE) that names no task, while `${value}` + a uid suffix does, is
  //    read as that task. Those are the subtasks written before `uidFor`
  //    existed, pointing at the create id instead of the uid derived from it.
  //    They are repaired on the wire above; this is what nests them at once,
  //    and what covers a row the repair has not reached or was refused.
  //
  // Keyed by `taskKey` — (list, uid) — not by the bare uid, and the parent is
  // resolved WITHIN the child's own list. A CalDAV UID is unique per
  // COLLECTION, so the same uid legitimately lives in two lists, and a
  // uid-keyed `byUid` is last-wins: the l1 child's `parent` resolved to the l2
  // copy, failed the same-list guard, and the subtask was dropped from the pane
  // ENTIRELY — invisible, so uncompletable and undeletable, while the sidebar
  // count still counted it. Where it did nest, both copies shared one set of
  // children, one progress ring and one fold state.
  const { parentByKey, kidsByParent } = useMemo(() => {
    const inList = new Map(tasks.map((t) => [taskKey(t), t] as const))
    const find = (list: string, uid: string) => inList.get(`${list}\u0000${uid}`)
    const parents = new Map<string, Task>()
    const kids = new Map<string, Task[]>()
    for (const t of tasks) {
      const raw = t.parent
      if (!raw) continue
      // The same-list rule is STRUCTURAL now — `find` only looks inside
      // `t.list` — rather than a whole-account lookup filtered afterwards. That
      // filter is what was silently discarding rows.
      const p = find(t.list, raw)
        ?? (LEGACY_PARENT.test(raw)
            ? uidCandidatesFor(raw).map((u) => find(t.list, u)).find(Boolean)
            : undefined)
      if (!p) continue
      parents.set(taskKey(t), p)
      const mine = kids.get(taskKey(p))
      if (mine) mine.push(t)
      else kids.set(taskKey(p), [t])
    }
    return { parentByKey: parents, kidsByParent: kids }
  }, [tasks])
  /** The parent TASK, not a uid — a uid cannot say which list it means. */
  const parentOf = (t: Task) => parentByKey.get(taskKey(t)) ?? null

  // Subtask progress is derived from that map rather than read off the DTO.
  // The server's child_count/completed_child_count are a snapshot of the last
  // refetch, so a subtask created or ticked just now left its parent's x/y
  // stale until an SSE bump landed a whole refetch later — while the nesting
  // beside it, already computed locally, had moved.
  const progressOf = (t: Task) => {
    const kids = kidsByParent.get(taskKey(t))
    // A parked child counts in the DENOMINATOR and never in the numerator, and
    // the two halves have different reasons.
    //
    // Not done, obviously — parking is the answer that explicitly is not
    // finishing. But it stays in the total, because the alternative contradicts
    // the rule the server applies to the same three rows: `_nothing_left_in`
    // counts a parked child as open and refuses to close the parent over it,
    // since parked work is still coming back. Dropping it from the total here
    // rendered "2/2" — visually finished — on a parent the backend was
    // deliberately keeping open. One of the two had to give, and the server is
    // right: the work is intended, just not now.
    return kids?.length
      ? { total: kids.length, done: kids.filter(isDone).length }
      : null
  }

  // A subtask reaches the DOM only underneath its own parent's row, so anything
  // whose parent isn't here has to stand on its own or it is not rendered at
  // all — invisible, and so uncompletable, uneditable and undeletable, while
  // the sidebar count still includes it. That is not a hostile-data edge case:
  // `parent` is a raw RELATED-TO UID with no existence check, another client
  // can delete a parent without cascading or point one across lists, and the
  // ordinary path is a completed parent with an open subtask while "show
  // completed" is off (the default) — the parent lands in `done`, which isn't
  // rendered, and the subtask goes with it.
  //
  // A PARKED parent counts as absent too, and it has to: it is excluded from
  // `active` by `showsOpen` whatever `showCompleted` says, so a rule that only
  // asked `isDone` left an OPEN subtask of a parked parent claiming to render
  // under a row that is not on the screen — and it rendered nowhere at all,
  // while the sidebar badge went on counting it. Exactly the failure the
  // paragraph above describes, reached by parking rather than by completing.
  // (It is not in the Parked pane either: the subtask is not parked, only its
  // parent is.)
  const shownKeys = new Set(shownTasks.map(taskKey))
  /** Done, and still kept where open work shows while it leaves (see `Hold`). */
  const held = (t: Task) => isDone(t) && holds.has(taskKey(t))
  /** Shown where open work is: open and not parked, or ticked here a moment ago
   *  and not yet gone. Every place the pane used to ask `!isHidden` for a ROW
   *  asks this; the counts still ask `isDone`. */
  const showsOpen = (t: Task) => !isParked(t) && (!isDone(t) || held(t))
  /** How far a kept row is on its way out: `hold` while its tick and strike
   *  draw, `leave` while it fades and folds. Undefined for every other row. */
  const exitOf = (t: Task): 'hold' | 'leave' | undefined =>
    held(t) ? (holds.get(taskKey(t))!.phase === 'leave' ? 'leave' : 'hold') : undefined
  /** When a hold ends: a row still drawing has its leave still to come. */
  const endOf = (h: Hold) => (h.phase === 'ink' ? h.until + h.leave : h.until)
  /** Under a parent that is leaving, whether `t` goes its own way: open work
   *  does (parked work fades with the parent, as finished work does), and so
   *  does a finished row whose own exit ends after the parent's. */
  const leavesOwnWay = (t: Task, p: Task) => {
    if (!isDone(t)) return !isParked(t)
    const ht = held(t) ? holds.get(taskKey(t)) : undefined
    const hp = holds.get(taskKey(p))
    return !!ht && !!hp && endOf(ht) > endOf(hp)
  }
  const rendersUnder = (t: Task) => {
    const p = parentOf(t)
    return p && shownKeys.has(taskKey(p))
      && (showCompleted || showsOpen(p)) && !isParked(p)
      // A parent on its way out takes with it the subtasks that leave with it:
      // open work moves to the top level as the fold starts rather than fading
      // away with it, unfinished, and coming back as a new row; and a finished
      // subtask whose own exit outlasts the parent's goes its own way too (one
      // ticked after it moved out, or one the server closed just after the
      // parent was ticked), while one leaving with it (the server closed both in
      // one climb) stays inside. With completed tasks shown the parent's next
      // place is "Completed", under which its subtasks hang anyway, so there
      // they all travel with it rather than jumping twice.
      && !(exitOf(p) === 'leave' && !showCompleted && leavesOwnWay(t, p)) ? p : undefined
  }
  // A RELATED-TO loop — which nothing on either side of the wire prevents —
  // leaves every task in it with a rendered parent, so a plain "no parent here"
  // test puts none of them at the top level and the whole ring disappears from
  // the pane. Walking up until the chain repeats finds the loop; its lowest uid
  // is elected the root, deterministically, so exactly one row anchors it and
  // the rest hang beneath (TaskGroup's `seen` stops the ring closing again).
  //
  // Parameterised by the "renders under" predicate rather than closing over
  // `rendersUnder`, because the Completed pane needs the identical election
  // over a DIFFERENT parent rule — see `completedTops` below. The two disagree
  // about which parents count, and they must not disagree about rings.
  const anchorsRing = (t: Task, under: (x: Task) => Task | undefined) => {
    const seen = new Set<string>([t.uid])
    for (let cur = under(t); cur; cur = under(cur)) {
      if (!seen.has(cur.uid)) { seen.add(cur.uid); continue }
      // `seen` now holds the whole ring plus the tail that led into it; only
      // the ring matters, and re-walking from `cur` collects exactly that.
      const ring: string[] = []
      for (let x: Task | undefined = cur; x && !ring.includes(x.uid); x = under(x)) {
        ring.push(x.uid)
      }
      return t.uid !== ring.reduce((a, b) => (a < b ? a : b))
    }
    return !!under(t)
  }
  const parentIsRendered = (t: Task) => anchorsRing(t, rendersUnder)
  const tops = shownTasks.filter((t) => !parentIsRendered(t))

  /** Ticks or unticks from a row or a card. Ticking under Field notes keeps the
   *  row where it is until its tick and strike have drawn, then lets it fold
   *  away (see `Hold`); under a preset or reduced motion `tickExit` is null and
   *  this is `toggle`, the row going at once as it always has. */
  const tick = (t: Task) => {
    const timing = fieldNotes && !isDone(t) ? tickExit() : null
    if (timing) {
      const now = performance.now()
      // The row itself only where the tick would take it off the screen: a row
      // at the top of the list, or any day card. A subtask under an open
      // parent stays on its own, struck, as it always has.
      const own = view !== 'list' || !parentIsRendered(t)
      // Its open ancestors, up to the server's own climb (_CLOSE_PARENT_DEPTH).
      const ancestors: string[] = []
      const seen = new Set([taskKey(t)])
      for (let p = parentOf(t); p && !seen.has(taskKey(p)) && ancestors.length < 8; p = parentOf(p)) {
        seen.add(taskKey(p))
        if (!isDone(p)) ancestors.push(taskKey(p))
      }
      setHolds((prev) => {
        const next = new Map(prev)
        if (own) next.set(taskKey(t), { phase: 'ink', until: now + timing.ink, ...timing })
        for (const k of ancestors) {
          // Renew a watch (each tick restarts its wait for the server's close); never
          // downgrade an ancestor that is already drawing or leaving.
          const cur = next.get(k)
          if (!cur || cur.phase === 'watch') next.set(k, { phase: 'watch', until: now + WATCH_MS, ...timing })
        }
        return next
      })
    }
    void toggle(t)
  }

  // Keeps the holds true to the tasks and moves them on. A held row that is no
  // longer done (unticked, or its write failed and was rolled back) or no longer
  // there is let go at once; a watched ancestor that has arrived done starts its
  // own ink. Then one timer, for the next deadline.
  useEffect(() => {
    if (holds.size === 0) return
    const byKey = new Map(tasks.map((t) => [taskKey(t), t] as const))
    const now = performance.now()
    let next: Map<string, Hold> | null = null
    for (const [key, h] of holds) {
      const t = byKey.get(key)
      if (!t || (h.phase !== 'watch' && !isDone(t))) {
        (next ??= new Map(holds)).delete(key)
      } else if (h.phase === 'watch' && isDone(t)) {
        (next ??= new Map(holds)).set(key, { ...h, phase: 'ink', until: now + h.ink })
      }
    }
    if (next) { setHolds(next); return }
    const due = Math.min(...[...holds.values()].map((h) => h.until))
    const timer = setTimeout(() => setHolds((prev) => advanceHolds(prev, due)), Math.max(0, due - now))
    return () => clearTimeout(timer)
  }, [holds, tasks])

  // Nesting goes as deep as the data does: a subtask can have subtasks of its
  // own, so the rows render as a tree rather than one parent and a flat run of
  // children. Built once here, keyed by the parent each row actually renders
  // under (so a child promoted to the top level takes its own descendants with
  // it rather than being orphaned twice over).
  const kidRows = useMemo(() => {
    const m = new Map<string, Task[]>()
    for (const t of shownTasks) {
      if (!parentIsRendered(t)) continue
      const key = taskKey(parentOf(t)!)
      const mine = m.get(key)
      if (mine) mine.push(t)
      else m.set(key, [t])
    }
    // Subtasks get the same order as top-level rows — they are collected in
    // array order above, which is exactly the thing that used to shuffle.
    for (const [p, kids] of m) m.set(p, sortTasks(kids))
    return m
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tasks, hiddenSet, showCompleted, parentByKey, holds])
  const childrenOf = useCallback(
    (t: Task) => kidRows.get(taskKey(t)) ?? [], [kidRows])

  // Folded subtask trees. Account-synced like the sidebar's collapsed groups,
  // so a tree you tidied away stays tidy on the next load and in the next
  // browser. Only uids that still name a task with children are kept: a task
  // deleted here or in another client would otherwise leave the set growing
  // forever, and re-creating a uid is impossible anyway.
  //
  // Pruned against `kidsByParent`, which is built from ALL `tasks` and is what
  // that sentence actually describes. It used to prune against `kidRows`, which
  // is built from `shownTasks` and only for rows whose parent is RENDERED RIGHT
  // NOW — so it meant "has a child on screen this instant". Any folded tree in a
  // hidden list, or under a completed parent while the default
  // showCompleted={false} was in force, was absent from it and got dropped the
  // moment the user folded anything else. `onCollapsedTasksChange` goes straight
  // to `saveSettingsSoon({collapsed_tasks})`, so the loss was written to the
  // account, survived a reload and followed the user to another browser.
  //
  // Re-keyed on `taskKey` like everything else here — with a TOLERATE-BOTH read,
  // because unlike the other maps this one is PERSISTED. `collapsed_tasks` is a
  // list of bare uids in the account's settings, written by every version of
  // this pane so far, and `onCollapsedTasksChange` goes straight to
  // `saveSettingsSoon`. A straight re-key would have matched none of them: every
  // folded tree in every account would have sprung open on first load, and the
  // prune below would then have written that loss back to the server.
  //
  // So a row is folded if EITHER spelling is present, the prune keeps a legacy
  // uid while any task still bears it, and a fold written from now on is written
  // as a key. The old entries retire as users touch them; nothing has to
  // migrate, and an account that is never touched keeps working.
  const collapsedSet = useMemo(() => new Set(collapsedTasks), [collapsedTasks])
  const legacyParents = useMemo(
    () => new Set([...kidsByParent.keys()].map((k) => k.split('\u0000')[1])),
    [kidsByParent])
  const isCollapsed = useCallback(
    (t: Task) => collapsedSet.has(taskKey(t)) || collapsedSet.has(t.uid),
    [collapsedSet])
  const setCollapsed = useCallback((t: Task, next: boolean) => {
    const key = taskKey(t)
    if (next === (collapsedSet.has(key) || collapsedSet.has(t.uid))) return
    // Drops BOTH spellings of this row, so toggling a legacy entry off does not
    // leave the uid behind to re-fold it on the next load.
    const kept = collapsedTasks.filter((x) =>
      x !== key && x !== t.uid && (kidsByParent.has(x) || legacyParents.has(x)))
    onCollapsedTasksChange(next ? [...kept, key] : kept)
  }, [collapsedSet, collapsedTasks, kidsByParent, legacyParents, onCollapsedTasksChange])
  // A fold follows its task to another list in `FoldFollower`, which App
  // keeps mounted whichever tab is open.
  // Sorted, not just filtered. These render straight into the list view, which
  // used to show them in raw array order — so a new task appeared at the bottom
  // and then jumped when the refetch replaced the array. `compareTasks` is a
  // total order, so the array's own order stops mattering entirely.
  //
  // `showsOpen` and not `!isDone`: it excludes parked rows, and keeps a row on
  // its way out. Parked work is neither active nor done, and it has its own
  // pane. Putting it in `done` would file setting-aside under finishing, which
  // is the exact conflation the state exists to break.
  const active = sortTasks(tops.filter(showsOpen))
  const done = sortTasks(tops.filter((t) => isDone(t) && !held(t)))
  // What the header counts: a row on its way out is already done.
  const openCount = active.filter((t) => !isDone(t)).length

  // ── the runs a drag can happen inside ────────────────────────────────────
  //
  // Every draggable row, with the RUN it is displayed in and where in that run
  // it sits. Two kinds of run: the pane's top-level rows (`''`, since no
  // `taskKey` can be empty) and one parent's subtasks.
  //
  // ONE map, read by all three things that have an opinion about a drag — which
  // side of the target the indicator draws on, whether the drop is legal at all,
  // and the sequence `reorder` splices. This replaces indices into
  // `sortTasks(tasks)`, which was the right answer while only top-level rows
  // could be dragged and the pane's own order was that sequence filtered. It
  // stops being the right answer for a subtask: the account-wide sequence and
  // one parent's sibling list can disagree about two rows the moment either was
  // created since the last drag (see `sortTasks` — an unplaced row is placed
  // "half a step before its first later neighbour", and that neighbour is a
  // different task in a subset than in the whole account). Measured there, a
  // downward drag could draw its line above the target and land the row above
  // it, both faithfully reporting a sequence nobody could see.
  //
  // Rows in the Completed section are absent on purpose: they are handed no
  // `drag`, so nothing can name them.
  const runs = new Map<string, { group: string; index: number; run: Task[] }>()
  const addRun = (group: string, run: Task[]) =>
    run.forEach((t, index) => runs.set(taskKey(t), { group, index, run }))
  // A row on its way out is no drop target and cannot be picked up.
  addRun('', active.filter((t) => !held(t)))
  for (const [parent, kids] of kidRows) addRun(parent, kids)

  const reorderDrag: ReorderDrag = {
    uid: orderUid,
    group: orderGroup,
    over: orderOver,
    below: orderUid !== null && orderOver !== null
      && (runs.get(orderUid)?.index ?? -1) < (runs.get(orderOver)?.index ?? -1),
    onStart: (uid, group = '') => {
      setOrderUid(uid)
      setOrderGroup(uid ? group : '')
      if (!uid) setOrderOver(null)
    },
    onOver: (uid, from) =>
      setOrderOver((o) => (uid === null ? (o === from ? null : o) : uid)),
    onDrop: (target) => {
      const dragged = orderUid
      setOrderUid(null)
      setOrderGroup('')
      setOrderOver(null)
      // Resolved back to the rows they name, and the ROWS are what goes on:
      // `reorder` splices by `taskKey`, because a uid is unique on the wire
      // (within one collection) but ambiguous in this merged array. Handing
      // over `a.uid` threw the disambiguation this line had just done away
      // again, which is what the finding was.
      const here = dragged ? runs.get(dragged) : undefined
      const there = runs.get(target)
      // Same run or nothing. The row's own handler has already refused a
      // cross-run drop, so this is the belt to that braces — and the one place
      // that could still be reached, since `runs` is rebuilt every render and a
      // drop can land after the rows underneath it have changed.
      if (!here || !there || here.group !== there.group) return
      const a = here.run[here.index]
      const b = there.run[there.index]
      if (a && b) void reorder(here.run, a, b)
    },
  }
  // Where new tasks land by default (first visible list); the list view's
  // quick-add offers a picker, day columns fall back to this.
  const defaultList = visibleLists[0]?.id ?? ''
  // Each row shows a small dot in its list's color.
  const dotFor = (t: Task) => colorOf(t.list)

  // ---- multi-day (3-day / week) bucketing: tasks land on their due date ----
  const span = view === 'week' ? 7 : 3
  const days = useMemo(() => {
    const start = new Date(anchor)
    start.setHours(0, 0, 0, 0)
    if (view === 'week') start.setDate(start.getDate() - start.getDay())
    return Array.from({ length: span }, (_, i) => addDays(start, i))
  }, [anchor, view, span])

  // Through `useToday`, not `ymd(new Date())` read once per render: nothing
  // re-renders this tab at midnight on its own (the provider changes only on an
  // SSE rev bump, which an idle account never produces), so a 3-day view left
  // open overnight kept the `today` accent, the "Today" label and the overdue
  // pool on yesterday's column. Home and Focus already rolled over via the
  // hook. The `anchor` the columns are laid out from stays as it is — only the
  // IDENTITY of today moves, so the columns do not jump under the reader.
  const todayKey = useToday()
  const dueDay = (t: Task) => (t.due ? dayKey(t.due) : null)
  // The dedicated "View completed" pane: every done/cancelled top-level task
  // (respecting hidden lists via `done`), most-recent due first, undated last.
  // The dated ones are reversed; the undated are appended rather than swept
  // along, since reversing the whole run would float them to the top.
  //
  // It needs its own top-level set rather than reusing `done`. `tops` calls a
  // task top-level when its parent is not RENDERED, and `rendersUnder` consults
  // the global `showCompleted` flag — but this pane shows done tasks regardless
  // of that flag. So with the default showCompleted={false} a completed child
  // of a completed parent was promoted to a row of its own, sitting beside the
  // parent it belongs under, and the tree the pane is meant to show was flat.
  //
  // A plain "my parent is not also done" test is a `tops` with the ring
  // handling stripped out, and it loses a done RELATED-TO ring completely:
  // every task in the ring has a done parent, so none of them is a top and the
  // pane renders none of them — not even a stub. Nothing on either side of the
  // wire prevents such a ring, and other clients write them. Reuse the same
  // election `tops` uses, over this pane's own parent rule.
  const completedUnder = (t: Task) => {
    const p = parentOf(t)
    return p && shownKeys.has(taskKey(p)) && isDone(p) ? p : undefined
  }
  const completedTops = shownTasks.filter(
    (t) => isDone(t) && !anchorsRing(t, completedUnder))
  const completedKids = useCallback((parent: Task) => {
    const kids = shownTasks.filter((t) => {
      if (!isDone(t)) return false
      const p = parentOf(t)
      return !!p && taskKey(p) === taskKey(parent)
    })
    return sortTasks(kids)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tasks, hiddenSet, parentByKey])
  // Most recently finished first — see `sortByCompletion`, shared with the Home
  // dashboard's module so the two panes cannot drift apart again.
  const completedTasks = sortByCompletion(completedTops)
  // Parked rows, most recently set aside first. `parked_at` is what makes that
  // orderable at all, and it is why the column is a timestamp: the pane a
  // parking file most wants is "what did I put down lately".
  //
  // EVERY parked row, flat — not the top-level ones. A subtask can be parked on
  // its own, and `!parentOf(t)` dropped exactly those: not here, not in the
  // active list (`isHidden`), not in the completed pane. Invisible, and so
  // impossible to bring back, which is the one thing this pane exists to do.
  // Flat rather than nested for the same reason: a parked parent's steps are
  // not themselves parked, so there is no sub-list to draw, and a parked step
  // under a parked parent appearing as its own row is a redundancy — where the
  // alternative is a hole.
  const parkedTasks = shownTasks
    .filter(isParked)
    .sort((a, b) => (b.parked_at ?? '').localeCompare(a.parked_at ?? ''))
  const openOn = (key: string) =>
    sortTasks(shownTasks.filter((t) => showsOpen(t) && dueDay(t) === key))
  const doneOn = (key: string) =>
    sortTasks(shownTasks.filter((t) => isDone(t) && !held(t) && dueDay(t) === key))
  // Overdue tasks pool in the today column — but only ones due before the
  // visible window, so a task never shows both there and in its own column.
  const firstKey = ymd(days[0])
  const overdue = sortTasks(shownTasks.filter((t) => {
    const d = dueDay(t)
    return showsOpen(t) && d !== null && d < todayKey && d < firstKey
  }))
  const undated = sortTasks(shownTasks.filter((t) => !isHidden(t) && !t.due))

  const fmtD = (d: Date) => d.toLocaleDateString(locale, { month: 'short', day: 'numeric' })

  // ── the split: the list, and the task it opens beside it ─────────────────
  //
  // On a wide window under the sidebar layout, a list-shaped pane keeps the
  // list on the left and opens a task on the right rather than over it. The day
  // columns want the whole width and Suggested opens nothing, so those keep the
  // modal, and so does every narrower window, a phone and Classic.
  const isMobile = useIsMobile()
  const wideSplit = useMinWidth(SPLIT_MIN)
  const splitState = useSplit('tasks')
  const paneId = showCompletedPane ? 'completed' : parkedOnly ? 'parked'
    : suggestedOnly ? 'suggested' : view === 'list' ? 'list' : 'days'
  const split = layout === 'sidebar' && !isMobile && wideSplit
    && (paneId === 'completed' || paneId === 'parked' || (paneId === 'list' && visibleLists.length > 0))

  // The row as it is now. While the form holds unsaved input it stays on the
  // last copy it saw, even when the row has gone (a list that failed to fetch),
  // so the input is never thrown away by something the owner did not do.
  const live = detail ? (tasks.find((t) => taskKey(t) === detail.key) ?? null) : null
  const lastShown = useRef<Task | null>(null)
  if (live) lastShown.current = live
  const shown = detail
    ? (live ?? (lastShown.current && taskKey(lastShown.current) === detail.key
      ? lastShown.current : detail.snap))
    : null
  // Read by handlers and effects that run before the next render, so a close
  // or an open made a moment ago is the one they see.
  const detailRef = useRef(detail)
  detailRef.current = detail
  // Whether the pane is what shows the open task, for a save that lands after
  // the window crossed the split's width.
  const splitRef = useRef(split)
  splitRef.current = split
  // Whether the open form holds unsaved input, as the form reports it: a ref for
  // the handlers (the form's effect runs before this view's in the same commit),
  // and state for the close rules to re-run on.
  const unsavedRef = useRef(false)
  const [detailUnsaved, setDetailUnsaved] = useState(false)
  const reportUnsaved = useCallback((u: boolean) => {
    unsavedRef.current = u
    setDetailUnsaved(u)
  }, [])
  // What was typed into a task's form, by task key, so it survives the form
  // remounting as the window crosses the split's width (pane to modal and
  // back). Dropped on every close and every open.
  const draftRef = useRef(new Map<string, TaskDraft>())
  // Bumped after a save in the pane lands: the form takes the saved row as its
  // baseline and keeps what is typed.
  const [rebase, setRebase] = useState(0)
  // The key of the task whose pane Save is in flight: Back waits for it, Save
  // ignores presses, the form's fields are read-only, and a row clicked
  // meanwhile is ignored. Beside it, for the handlers, the token of the newest
  // save: each save has its own, so an older one finishing leaves a newer one in
  // flight.
  const [saving, setSaving] = useState<string | null>(null)
  const savingRef = useRef<number | null>(null)
  const saveSeq = useRef(0)
  // The token of the newest pane save of each task, by key: only that save's
  // landing rebases the form. An older one landing first would take what the
  // newer one sent for saved, and a failure of the newer one would then leave
  // its input looking saved. The pane's ✕, Escape, Back, Park, Won't do,
  // Delete and "Add subtask" wait for a save, so two saves of one task overlap
  // only by the route that does not: ✕ in the modal, which opens instead of
  // the pane once the window has narrowed during the save, or the view has
  // switched to one without the split (3-Day, Week, Suggested).
  const latestFor = useRef(new Map<string, number>())
  // The pane's reminder write, sent by its Save just before the PATCH: the save
  // waits for it before rebasing, so the row it rebases on carries it.
  const reminderWrite = useRef<Promise<boolean> | null>(null)
  const paneLayer = useRef(0)
  const lastFocusedInPane = useRef<HTMLElement | null>(null)
  const listPaneRef = useRef<HTMLDivElement>(null)
  const taskPaneRef = useRef<HTMLDivElement>(null)
  // Where focus goes once the pane has closed: the row, or where it was.
  const pendingFocus = useRef<{ key: string; index: number } | null>(null)
  const openIndex = useRef(-1)
  const cancelAsk = useRef<(() => void) | null>(null)
  const paneRows = () => [...(listPaneRef.current?.querySelectorAll<HTMLElement>('[data-task-key]') ?? [])]

  const doOpen = (t: Task) => {
    const key = taskKey(t)
    const was = detailRef.current
    if (was) draftRef.current.delete(was.key)
    draftRef.current.delete(key)
    unsavedRef.current = false
    setDetailUnsaved(false)
    pendingFocus.current = null
    openIndex.current = -1
    const next = { key, snap: t }
    detailRef.current = next
    setDetail(next)
  }
  /** Open a task. In the split, another task holding unsaved input asks first:
   *  switching rows there throws the input away without closing anything. While
   *  its Save is in flight the click is ignored, as the modal ignored the list
   *  behind it between Save and close: the form is read-only meanwhile, and a
   *  failure stays on the input, for a retry. */
  const open = (t: Task) => {
    const was = detailRef.current
    // Already open: nothing to do, and its draft must stay.
    if (was?.key === taskKey(t)) return
    if (split && was && saving === was.key && savingRef.current !== null) return
    if (split && was && unsavedRef.current) {
      cancelAsk.current?.()
      cancelAsk.current = askDiscard({
        discard: () => doOpen(t),
        keep: () => { lastFocusedInPane.current?.focus({ preventScroll: true }) },
      }, paneLayer.current)
      return
    }
    doOpen(t)
  }
  /** Close the open task, or, with `key`, only if it is still that one (a write
   *  that resolves after the owner moved on closes nothing). `focus` sends
   *  focus to its row once the pane is gone; the modal's layer does that itself. */
  const closeDetail = (focus: boolean, key?: string) => {
    const d = detailRef.current
    if (!d || (key !== undefined && d.key !== key)) return
    draftRef.current.delete(d.key)
    if (focus && split) pendingFocus.current = { key: d.key, index: openIndex.current }
    unsavedRef.current = false
    setDetailUnsaved(false)
    detailRef.current = null
    setDetail(null)
  }
  // An ask about switching rows goes with the task it was about.
  useEffect(() => () => { cancelAsk.current?.(); cancelAsk.current = null }, [detail])

  // Whether the open task is still on screen in this pane: one of the rows the
  // pane renders at the top, or under a parent that is on screen itself. `up`
  // climbs by the relation the pane renders by: in the list `rendersUnder`, as
  // `kidRows` does (a done or parked child of an open parent is under it, but a
  // done parent with completed tasks hidden, or a parked one, renders no
  // children); in Completed `parentOf`, `completedKids` rendering the done
  // children of a done parent. A fold does not count: it hides the row, which
  // still belongs to the pane. The walk stops at a RELATED-TO ring and at a
  // depth no real tree reaches.
  const rendersIn = (t: Task, tops: Set<string>, under: (x: Task) => boolean,
    up: (x: Task) => Task | null) => {
    const seen = new Set<string>()
    for (let cur: Task | null = t; cur && seen.size < 50; cur = up(cur)) {
      const k = taskKey(cur)
      if (tops.has(k)) return true
      if (seen.has(k) || !under(cur)) return false
      seen.add(k)
    }
    return false
  }
  const onScreen = !!live && shownKeys.has(taskKey(live)) && (
    paneId === 'list'
      ? rendersIn(live, new Set([...active, ...(showCompleted ? done : [])].map(taskKey)), () => true,
        (x) => rendersUnder(x) || null)
      : paneId === 'completed' ? rendersIn(live, new Set(completedTasks.map(taskKey)), isDone, parentOf)
        // Flat: every parked row is a row of its own.
        : paneId === 'parked' ? isParked(live)
          : false)
  // Another pane: what was open belonged to the last one, unless it holds input.
  // Without the split (the day columns) that task then shows as the modal.
  const lastPane = useRef(paneId)
  useEffect(() => {
    if (lastPane.current === paneId) return
    lastPane.current = paneId
    if (!unsavedRef.current) closeDetail(false)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paneId])
  // The same pane, and the task has left it (ticked, parked, deleted, its list
  // hidden): the pane goes back to empty. `onScreen` covers a tick's hold.
  useEffect(() => {
    // An open made after this render is judged on the next one, against its own
    // row: `onScreen` here is the task this render was for.
    if (detailRef.current !== detail) return
    if (!split || !detailRef.current || unsavedRef.current || onScreen) return
    closeDetail(true)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paneId, live, showCompleted, hiddenSet, split, onScreen, detailUnsaved])
  // Where the open row sits among the rendered rows, kept while it is there, so
  // focus can go to its neighbour once it has gone.
  useLayoutEffect(() => {
    if (!split || !detail) return
    const at = paneRows().findIndex((r) => r.dataset.taskKey === detail.key)
    if (at >= 0) openIndex.current = at
  })
  // After the pane closes: the same row, else the row now in its place (or the
  // last), else the pane. Only when focus went with the pane; focus anywhere
  // else was put there by the owner.
  useLayoutEffect(() => {
    const p = pendingFocus.current
    if (detail || !p) return
    pendingFocus.current = null
    const now = document.activeElement
    if (now && now !== document.body && now.isConnected) return
    const rows = paneRows()
    const el = rows.find((r) => r.dataset.taskKey === p.key)
      ?? rows[p.index] ?? rows[rows.length - 1] ?? taskPaneRef.current
    el?.focus({ preventScroll: true })
  }, [detail])
  // The row that is open, marked in the list, only where the list is beside it.
  const openKey = split ? detail?.key ?? null : null
  // The editor's "+ sub", under Field notes, where a touchscreen row shows none.
  const canAddSub = fieldNotes && !parkedOnly && !suggestedOnly && (showCompletedPane || view === 'list')

  // The quick add, placed under the header (Classic) or at the foot of the
  // pane as a composer (the sidebar layout) — one element in one spot, so the
  // DOM order is the order on screen. See the matching note in TodayView.
  const footComposer = layout === 'sidebar'
  const quickAdd = defaultList && (
    <QuickAdd onSubmit={addTask}
      onExpand={(listId, summary) => setAdding({ listId, summary })}
      defaultList={defaultList} lists={visibleLists} fieldNotes={fieldNotes} />
  )

  return (
    <div className="work" data-split={split ? '' : undefined}
      style={split ? splitState.style : undefined}>
      {/* The raw order, not `lists`: dragging a row here PROPPATCHes
          calendar-order onto every collection in Radicale, and the grouped
          order is an app-only view that has no business rewriting what other
          CalDAV clients read. The rail looks identical either way — its group
          sections are filters, so they preserve relative order. */}
      {/* In the app sidebar under the sidebar layout (see shell.tsx), where
          the app owns the fold; in place, with its own, everywhere else. */}
      <NavCollections>
      <Sidebar kind="list" items={serverOrderedLists}
        countOf={(l) => l.open_count} onItems={setLists} api={listApi}
        collapsed={sideCollapsed} onToggle={embedded ? undefined : onToggleSide}
        hiddenIds={hiddenSet} onHiddenChange={onHiddenListsChange}
        groups={groups} onGroupsChange={onGroupsChange}
        collapsedGroups={collapsedGroups} onCollapsedGroupsChange={onCollapsedGroupsChange}
        completedActive={completedOnly}
        onToggleCompleted={() => {
          setCompletedOnly((v) => !v); setParkedOnly(false); setSuggestedWanted(false)
        }}
        parkedActive={parkedOnly}
        onToggleParked={() => {
          setParkedOnly((v) => !v); setCompletedOnly(false); setSuggestedWanted(false)
        }}
        suggestedActive={suggestedOnly}
        onToggleSuggested={(sug.enabled || sug.items.length > 0) ? () => {
          setSuggestedWanted((v) => !v); setCompletedOnly(false); setParkedOnly(false)
        } : undefined}
        suggestedCount={sug.items.length} />
      </NavCollections>

      {/* `data-pane` names which of the five panes this is, for the sidebar
          layout's column width: the list-shaped ones read at a measure, the
          day columns take the whole pane. An attribute, so Classic, which
          styles none of it, draws exactly what it did. */}
      <div className="content" ref={listPaneRef} id={split ? 'tasks-list-pane' : undefined}
        data-pane={paneId}>
        <div className="content-head">
          <span className="content-title">
            {showCompletedPane ? tr('tasks.completed')
              : parkedOnly ? tr('tasks.parked')
              : suggestedOnly ? tr('mail.sug.title') : tr('tasks.allLists')}
          </span>
          <span className="content-sub">
            {showCompletedPane
              ? tr('tasks.completedCount', { count: completedTasks.length })
              : parkedOnly
              ? tr('tasks.parkedCount', { count: parkedTasks.length })
              : suggestedOnly
              ? tr('mail.sug.count', { count: sug.items.length })
              : view === 'list'
                ? tr('tasks.openCount', { count: openCount })
                : tr('tasks.range',
                  { from: fmtD(days[0]), to: fmtD(days[span - 1]) })}
          </span>
          <span className="spacer" />
          {!completedOnly && !parkedOnly && !suggestedOnly && view !== 'list' && (
            <div className="range-nav">
              <button className="icon-btn" title={fieldNotes ? undefined : tr('tasks.earlier')}
                aria-label={tr('tasks.earlier')}
                onClick={() => setAnchor(addDays(days[0], -span))}>‹<IconInk icon="left" /></button>
              <button className="btn ghost" onClick={() => setAnchor(new Date())}>
                {tr('tasks.today')}
              </button>
              <button className="icon-btn" title={fieldNotes ? undefined : tr('tasks.later')}
                aria-label={tr('tasks.later')}
                onClick={() => setAnchor(addDays(days[0], span))}>›<IconInk icon="right" /></button>
            </div>
          )}
          {!completedOnly && !parkedOnly && !suggestedOnly && (
            // --n and --i place the sliding thumb under the active segment;
            // useSegmentThumb corrects it from the measured segment.
            <div className="view-tabs" role="tablist" aria-label={tr('tasks.viewTabs')}
              ref={viewTabsRef}
              style={{
                '--n': VIEWS.length,
                '--i': Math.max(0, VIEWS.findIndex(([v]) => v === view)),
              } as CSSProperties}>
              {VIEWS.map(([v, label]) => (
                <button key={v} role="tab" aria-selected={view === v}
                  className={`view-tab ${view === v ? 'active' : ''}`}
                  onClick={() => onView(v)}>{tr(label)}<TabInk /></button>
              ))}
            </div>
          )}
        </div>

        {showCompletedPane ? (
          <div className="scroll">
            {completedTasks.length === 0 && (
              <div className="empty">{tr('tasks.noCompleted')}</div>
            )}
            {completedTasks.map((t) => (
              <TaskGroup key={taskKey(t)} task={t} childrenOf={completedKids} dot={dotFor(t)}
                progressOf={progressOf} isCollapsed={isCollapsed} onCollapse={setCollapsed}
                onToggle={tick} onRemove={remove} onOpen={open} onAddSub={addSub} openKey={openKey}
                fieldNotes={fieldNotes} subFor={subFor} onSubShown={() => setSubFor(null)} />
            ))}
          </div>
        ) : parkedOnly ? (
          <div className="scroll">
            {parkedTasks.length === 0 && (
              <div className="empty">{tr('tasks.noParked')}</div>
            )}
            {/* Rows rather than groups: a parked parent's steps are not parked
                (see `parkedTasks`), so there is no sub-list to draw here. The
                un-park button is the one control the pane needs — this is a
                place to pick something back up, and everything else about the
                task is a press away in the editor. */}
            {parkedTasks.map((t) => (
              <div className="task-row" key={taskKey(t)}
                data-open={openKey === taskKey(t) ? '' : undefined}>
                <span className="list-dot"
                  style={dotFor(t) ? { background: dotFor(t)! } : undefined} />
                <button className="task-main" onClick={() => open(t)} data-task-key={taskKey(t)}
                  aria-current={openKey === taskKey(t) ? 'true' : undefined}>
                  <span className="task-title">{t.summary}</span>
                </button>
                <span className="task-meta">
                  {t.parked_at && (
                    <span className="due mono">
                      {tr('tasks.parkedOn', { when: fmtD(new Date(t.parked_at)) })}
                    </span>
                  )}
                </span>
                <button className="btn ghost" onClick={() => void park(t, false)}>
                  {tr('tasks.unpark')}
                </button>
              </div>
            ))}
          </div>
        ) : suggestedOnly ? (
          <SuggestionsPane onExpire={onExpire} lists={lists}
            items={sug.items} loaded={sug.loaded} error={sug.error}
            onApprove={sug.approve} onReject={sug.reject} />
        ) : visibleLists.length === 0 ? (
          // Three states, not two. Before a fetch has landed there is nothing
          // to say about the account: telling a user with a dozen lists to
          // "create a list to get started" was the loudest thing on screen
          // during every cold load and every tab switch.
          <div className="empty" aria-busy={!listsLoaded || undefined}>
            {fieldNotes && listsLoaded && (
              <div className="view-drawing" aria-hidden="true">
                <ViewDrawing view="tasks" day={todayKey} state={EMPTY_DAY} />
              </div>
            )}
            {!listsLoaded
              ? tr('common.loading')
              : lists.length === 0
                ? tr('tasks.createListFirst')
                : tr('tasks.allHidden')}
          </div>
        ) : view === 'list' ? (
          <>
            {!footComposer && quickAdd}
            {/* A pane that is short and does not say so is a confident lie about
                the account, which is the whole reason the fan-out below became
                `allSettled`. Named, and retryable: the effect keys on `rev`,
                which only moves when the SERVER publishes a change, so an idle
                account had no way back short of reloading the page. Modelled on
                `.cal-partial` next door, which answers the same question for a
                month that is missing one collection. */}
            {taskListErrors.length > 0 && (
              <div className="cal-partial" role="status">
                {tr('tasks.partial', { lists: taskListErrors.join(', ') })}{' '}
                <button className="btn ghost" onClick={reloadTasks}>
                  {tr('common.retry')}
                </button>
              </div>
            )}
            <div className="scroll">
              {active.map((t) => (
                <TaskGroup key={taskKey(t)} task={t} childrenOf={childrenOf} dot={dotFor(t)}
                  progressOf={progressOf} isCollapsed={isCollapsed} onCollapse={setCollapsed}
                  onToggle={tick} onRemove={remove} onOpen={open} onAddSub={addSub} openKey={openKey}
                  drag={held(t) ? undefined : reorderDrag} leaving={exitOf(t) === 'leave'}
                  fieldNotes={fieldNotes} subFor={subFor} onSubShown={() => setSubFor(null)} />
              ))}
              {active.length === 0 && taskListErrors.length === 0 && (
                <div className="empty" aria-busy={!loaded || undefined}>
                  {/* One drawing on the screen: the split's empty pane has it. */}
                  {fieldNotes && loaded && !split && (
                    <div className="view-drawing" aria-hidden="true">
                      <ViewDrawing view="tasks" day={todayKey} state={EMPTY_DAY} />
                    </div>
                  )}
                  {loaded ? tr('tasks.nothingToDo') : tr('common.loading')}
                </div>
              )}
              {showCompleted && done.length > 0 && (
                <>
                  <div className="section-label label">
                    {tr('tasks.completedSection', { count: done.length })}
                  </div>
                  {done.map((t) => (
                    <TaskGroup key={taskKey(t)} task={t} childrenOf={childrenOf} dot={dotFor(t)}
                      progressOf={progressOf} isCollapsed={isCollapsed} onCollapse={setCollapsed}
                      onToggle={tick} onRemove={remove} onOpen={open} onAddSub={addSub} openKey={openKey}
                      fieldNotes={fieldNotes} subFor={subFor} onSubShown={() => setSubFor(null)} />
                  ))}
                </>
              )}
            </div>
            {footComposer && quickAdd && <div className="composer-foot">{quickAdd}</div>}
          </>
        ) : (
          <>
            {undated.length > 0 && (
              <div className="undated-hint">
                {tr('tasks.undatedHidden', { count: undated.length })}
                <button onClick={() => onView('list')}>{tr('tasks.switchToList')}</button>
              </div>
            )}
            {/* Overdue tasks pool on today's column; when the visible window
                doesn't include today they'd silently vanish — point back. */}
            {overdue.length > 0 && !days.some((d) => ymd(d) === todayKey) && (
              <div className="undated-hint">
                {tr('tasks.overdueHidden', { count: overdue.length })}
                <button onClick={() => setAnchor(new Date())}>{tr('tasks.jumpToToday')}</button>
              </div>
            )}
            <div className={`day-cols cols-${span}`}>
              {days.map((d) => {
                const key = ymd(d)
                return (
                  <DayColumn key={key} date={d} isToday={key === todayKey}
                    open={openOn(key)} done={showCompleted ? doneOn(key) : []}
                    overdue={key === todayKey ? overdue : []} dotOf={dotFor} exitOf={exitOf}
                    onToggle={tick} onOpen={open}
                    onAdd={(summary) => addTask(defaultList, summary, key)}
                    dragActive={dragUid !== null} onDropTask={() => dropOnDay(key)}
                    onDragTask={setDragUid} fieldNotes={fieldNotes} />
                )
              })}
            </div>
          </>
        )}
      </div>

      {split && (
        <PaneDivider id="tasks" controls="tasks-list-pane" onCommit={splitState.commit}
          label={tr('split.resize')} />
      )}
      {/* A plain container, not a landmark: the task inside is labelled by its
          own heading. Focusable so focus has somewhere to land when the task
          closes and no row is left to take it. */}
      {split && (
        <div className="task-pane" tabIndex={-1} ref={taskPaneRef}>
          {detail && shown ? (
            <TaskPane key={detail.key} task={shown} lists={visibleLists} defaultList={shown.list}
              draft={draftRef.current.get(detail.key)}
              onDraft={(d) => draftRef.current.set(detail.key, d)}
              rebase={rebase} onUnsaved={reportUnsaved}
              busy={saving === detail.key}
              onLayer={(id) => { paneLayer.current = id }}
              lastFocused={lastFocusedInPane}
              onClose={() => closeDetail(true)}
              // Save leaves the pane open on the task, so the form takes the
              // saved row as its baseline once the write has landed. A failure
              // leaves the old baseline, so the next Save sends it all again. A
              // move follows the task to its new list; won't-do takes the row
              // off the list, so the pane closes with it. While the write is in
              // flight the form is read-only and a row clicked is ignored.
              //
              // A reminder-only edit has nothing to PATCH, and an empty PATCH
              // would PUT the task back unchanged: its own write is the save.
              onSave={(patch, moveTo) => {
                const t = shown
                const key = detail.key
                const token = ++saveSeq.current
                const reminder = reminderWrite.current
                reminderWrite.current = null
                savingRef.current = token
                latestFor.current.set(key, token)
                setSaving(key)
                void (async () => {
                  try {
                    let ok = true
                    if (Object.keys(patch).length > 0) ok = await saveDetail(t, patch)
                    let now = key
                    if (ok && moveTo) {
                      ok = await moveTask(t, moveTo)
                      if (ok && detailRef.current?.key === key) {
                        now = taskKey({ ...t, list: moveTo })
                        // The form remounts under the new key (the modal, if
                        // the window narrowed meanwhile), so what is typed
                        // goes with it. A move onto the list it is in keeps
                        // the key, and the draft with it.
                        if (now !== key) {
                          const d = draftRef.current.get(key)
                          if (d) draftRef.current.set(now, d)
                          draftRef.current.delete(key)
                        }
                        const next = { key: now, snap: t }
                        detailRef.current = next
                        setDetail(next)
                      }
                    }
                    if (!ok) return
                    // The rebase reads the row, which has the reminder once its
                    // own write has landed. One that failed is back on the row
                    // as it was, and the rebase keeps it typed, for a retry.
                    if (reminder) await reminder
                    // The pane sends what is left of the draft again from its
                    // rebase. With the modal showing (the window narrowed
                    // meanwhile) the draft stays, for the pane it hands back
                    // to, and the modal's own rebase writes the rebased one.
                    if (splitRef.current) {
                      draftRef.current.delete(key)
                      draftRef.current.delete(now)
                    }
                    if (patch.status === 'CANCELLED') closeDetail(true, key)
                    else if (detailRef.current?.key === now && latestFor.current.get(key) === token) {
                      setRebase((r) => r + 1)
                    }
                  } finally {
                    // Only this save's: a newer one keeps its own.
                    if (savingRef.current === token) {
                      savingRef.current = null
                      setSaving(null)
                    }
                  }
                })()
              }}
              onReminderChange={(m) => { reminderWrite.current = setReminder(shown, m) }}
              onPark={(next) => { void park(shown, next); closeDetail(true) }}
              // Moves nothing but a line on the form, and the form reads the
              // live row, so it stays open and needs no patching.
              onForgetOriginalDue={() => { void forgetOriginalDue(shown) }}
              onDeadlineMoved={(moved) => { void setDeadlineMoved(shown, moved) }}
              onDelete={() => { remove(shown); closeDetail(true) }}
              onAddSub={canAddSub
                ? () => { const k = detail.key; closeDetail(false); setSubFor(k) } : undefined} />
          ) : (
            <div className="task-pane-blank">
              {fieldNotes && (
                <div className="view-drawing task-pane-drawing" aria-hidden="true">
                  <ViewDrawing view="tasks" day={todayKey} state={EMPTY_DAY} />
                </div>
              )}
              <Hint as="p" className="hintline task-pane-empty">{tr('tasks.pane.empty')}</Hint>
            </div>
          )}
        </div>
      )}

      {!split && detail && shown && (
        <TaskModal key={detail.key} task={shown} lists={visibleLists} defaultList={shown.list}
          draft={draftRef.current.get(detail.key)}
          onDraft={(d) => draftRef.current.set(detail.key, d)}
          // A pane save that lands after the window narrowed rebases this form
          // instead, and its draft then carries the saved row for the pane.
          rebase={rebase}
          onUnsaved={reportUnsaved}
          onClose={() => closeDetail(false)}
          onCreate={() => {}}
          // A new list is a move after the edit, never inside it: the PATCH
          // has to land on the list the task is in, and the move takes the
          // edited task across. An edit that changes nothing else sends no
          // PATCH, which would only PUT the task back unchanged; nor does one
          // that changes only the reminder, which has its own write.
          //
          // A failed PATCH stops the move, so one Save is never half-applied.
          onSave={(patch, moveTo) => {
            const t = shown
            if (Object.keys(patch).length === 0 && !moveTo) {
              closeDetail(false)
              return
            }
            void (async () => {
              if (!moveTo || Object.keys(patch).length > 0) {
                if (!(await saveDetail(t, patch)) || !moveTo) return
              }
              await moveTask(t, moveTo!)
            })()
            closeDetail(false)
          }}
          onReminderChange={(m) => { void setReminder(shown, m) }}
          // Closes after either. Both answers take the row out of the pane
          // behind the modal, so leaving it open would show the editor for
          // something no longer on screen.
          onPark={(next) => { void park(shown, next); closeDetail(false) }}
          // Does NOT close, unlike the two above, and the difference is the
          // row: parking and deleting take it out of the pane behind the
          // modal, so an editor left open would be showing something that is
          // no longer there. Forgetting a remembered deadline moves nothing —
          // it takes one line off this form — and closing the whole editor
          // over it would throw away any unsaved edit in the fields above.
          //
          // The form is handed the live row, which the write paints at once
          // (`data.tsx`), so there is no copy here to patch.
          onForgetOriginalDue={() => { void forgetOriginalDue(shown) }}
          // Stays open for the reason Clear does: the answer moves nothing but
          // a line on this form.
          onDeadlineMoved={(moved) => { void setDeadlineMoved(shown, moved) }}
          onDelete={() => { remove(shown); closeDetail(false) }}
          // Field notes: on a touchscreen the rows show no tools, so the editor
          // carries "+ sub". It closes, then opens the row's own inline field.
          onAddSub={canAddSub
            ? () => { const k = detail.key; closeDetail(false); setSubFor(k) } : undefined}
          onMultiple={() => {}} />
      )}

      {adding && (
        <TaskModal task={null} lists={visibleLists} defaultList={adding.listId}
          initialTitle={adding.summary}
          onClose={() => setAdding(null)}
          onCreate={create}
          onSave={() => {}}
          onDelete={() => {}}
          onMultiple={(listId, summary) => { setAdding(null); setBulk({ listId, summary }) }} />
      )}

      {bulk && (
        <AddMultipleModal lists={visibleLists} defaultList={bulk.listId}
          initialTitle={bulk.summary}
          onSubmit={createMany} onClose={() => setBulk(null)} />
      )}
    </div>
  )
}

/** How far in a row may be indented before the titles have nowhere left to go.
 *  Deeper tasks still render, they just stop stepping right. */
const MAX_INDENT = 6

/**
 * One task and everything beneath it.
 *
 * Recursive, because a subtask can have subtasks of its own — the wire has
 * always allowed it (RELATED-TO is just a UID) and the flat parent-plus-children
 * render was the only thing standing in the way. `seen` carries the ancestors on
 * the current path: RELATED-TO has no cycle check on either side of the wire, so
 * a loop authored by another client would otherwise recurse until the stack
 * gave out. A row already on its own path is dropped rather than repeated.
 */
function TaskGroup({ task, childrenOf, dot, progressOf, depth = 0, seen, group = '',
  isCollapsed, onCollapse, onToggle, onRemove, onOpen, onAddSub, drag, leaving = false,
  fieldNotes, subFor, onSubShown, openKey }: {
  task: Task
  childrenOf: (t: Task) => Task[]
  dot?: string | null
  progressOf: (t: Task) => Progress
  depth?: number
  /** Ancestors on the path here, as `taskKey`s — a bare uid could stop a ring
   *  that does not exist, or fail to stop one that does. */
  seen?: ReadonlySet<string>
  /** The run this row is displayed in: `''` at the top level, else the
   *  `taskKey` of the parent it renders under. Only rows in the same run may be
   *  dropped on each other — see `ReorderDrag.group`. */
  group?: string
  isCollapsed: (t: Task) => boolean
  onCollapse: (t: Task, next: boolean) => void
  onToggle: (t: Task) => void; onRemove: (t: Task) => void
  onOpen: (t: Task) => void; onAddSub: (parent: string, summary: string) => void
  /** Manual reorder, list view only (opt-in). Wraps the whole subtree, not just
   *  the row, so a parent takes its subtasks with it — and a subtask takes its
   *  own, since this is the same component the whole way down.
   *
   *  Subtasks reorder AMONG THEIR SIBLINGS. Steps are the ordinary reason to
   *  have subtasks and "first, then, then" is not a spelling the intrinsic keys
   *  can express: an undated, unprioritised run of them sorts alphabetically,
   *  which is an order nobody chose. They were unreorderable only because
   *  `drag` stopped at the top level, and the persistence has been able to
   *  carry them all along — `sort_order` is one account-wide sequence and
   *  `reorder` has always sent every task in it, subtasks included. */
  drag?: ReorderDrag
  /** Ticked a moment ago and now fading and folding away, subtasks and all
   *  (see `Hold`). Only ever set on a top-level row. */
  leaving?: boolean
  fieldNotes: boolean
  /** The `taskKey` of the row the editor asked to add a subtask under; that
   *  row opens its inline field and calls `onSubShown`. */
  subFor?: string | null
  onSubShown?: () => void
  /** The `taskKey` of the task open in the split's pane, whose row is marked. */
  openKey?: string | null
}) {
  const tr = useT()
  const [adding, setAdding] = useState(false)
  // The same pair of calls the row's own "+ sub" makes.
  useEffect(() => {
    if (subFor === taskKey(task)) { onCollapse(task, false); setAdding(true); onSubShown?.() }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [subFor])
  /** The last press on this row landed in a text field. Written on mousedown and
   *  read on dragstart — see the wrapper's comment for why the obvious
   *  `e.target` test cannot do this job. */
  const grabbedText = useRef(false)
  const kids = childrenOf(task).filter((k) => !seen?.has(taskKey(k)))
  const folded = isCollapsed(task)
  const path = useMemo(
    () => new Set([...(seen ?? []), taskKey(task)]), [seen, task])
  const indent = Math.min(depth, MAX_INDENT)
  /**
   * A row in flight belongs to this row's own run, so this row is a place it
   * can land.
   *
   * FALSE IS NOT "IGNORE THE EVENT" — it is "this is not my drop, let it
   * bubble". The wrapper contains the whole subtree, so an ancestor's handler is
   * always behind this one, and letting the event through is what makes the
   * nesting read correctly from both directions: a TOP-LEVEL row dragged over
   * some subtask still targets that subtask's top-level ancestor, exactly as it
   * did when subtasks had no handlers at all; and a SUBTASK dragged over a
   * nephew targets its own sibling, the branch that nephew hangs from. One rule,
   * and both cases fall out of it.
   *
   * `uid !== null` because nothing else here says a drag of OURS is in flight:
   * `group` is `''` at rest, which is a real run, so without this every
   * top-level row would offer itself as a drop target for a file dragged in
   * from the desktop.
   */
  const mine = !!drag && drag.uid !== null && drag.group === group
  const box = useRef<HTMLDivElement>(null)
  useLeaving(box, leaving)
  return (
    <div ref={box}
      className={leaving ? 'leaving' : drag
        ? `task-drag ${mine && drag.over === taskKey(task) && drag.uid !== taskKey(task)
            ? (drag.below ? 'drag-over drag-below' : 'drag-over') : ''}`
        : undefined}
      draggable={!!drag}
      // WHERE THE GRAB LANDED, recorded on the way down.
      //
      // `draggable` is on the row wrapper, so a press inside the nested inline
      // "add subtask" field starts a drag of the PARENT task — selecting text
      // there silently reorders the list, and issues a real `reorderTasks`
      // write. A gesture that begins on a text field belongs to that field.
      //
      // This was guarded by testing `e.target` inside `onDragStart`, WHICH DOES
      // NOTHING. Measured in Chromium: a `dragstart` is fired at the drag SOURCE
      // NODE — this wrapper — never at the node under the pointer, so
      // `closest('input, …')` was always null and the arm never ran. The comment
      // above it described a regression it did not prevent. jsdom does not model
      // that (it dispatches wherever a test names), so the guard looked fine and
      // no test could tell: the drag tests here fire `dragStart` at the wrapper,
      // so nothing failed when it worked and nothing failed when it did not.
      //
      // `mousedown` DOES target the deepest node, so the answer is recorded
      // there and read below. Same fix, same reason, as `TodayView`'s row.
      onMouseDown={drag && ((e) => {
        grabbedText.current = !!(e.target as HTMLElement)
          ?.closest?.('input, textarea, [contenteditable]')
      })}
      onDragStart={drag && ((e) => {
        if (grabbedText.current) {
          e.preventDefault()
          return
        }
        // The browser picks the INNERMOST draggable under the pointer as the
        // source, and the event then bubbles through every wrapper above it —
        // so without this each ancestor would overwrite the answer in turn and
        // the outermost row would be the one reported as carried. Grabbing a
        // subtask would always have picked up its top-level parent.
        e.stopPropagation()
        drag.onStart(taskKey(task), group)
        e.dataTransfer.effectAllowed = 'move'
        // Firefox refuses to start a drag with nothing on the transfer.
        e.dataTransfer.setData('text/plain', task.uid)
      })}
      onDragOver={drag && ((e) => {
        if (!mine) return                      // not my drop — see `mine`
        e.preventDefault()
        e.stopPropagation()
        drag.onOver(taskKey(task))
      })}
      onDragLeave={drag && ((e) => {
        if (!mine) return
        e.stopPropagation()
        drag.onOver(null, taskKey(task))
      })}
      onDrop={drag && ((e) => {
        if (!mine) return
        e.preventDefault()
        e.stopPropagation()
        drag.onDrop(taskKey(task))
      })}
      onDragEnd={drag && ((e) => { e.stopPropagation(); drag.onStart(null) })}>
      <TaskRow task={task} dot={dot} depth={indent} progress={progressOf(task)}
        collapsed={kids.length > 0 ? folded : undefined}
        onCollapse={(next) => onCollapse(task, next)}
        onToggle={onToggle} onRemove={onRemove} onOpen={onOpen}
        onAddSub={() => { onCollapse(task, false); setAdding(true) }}
        open={!!openKey && openKey === taskKey(task)}
        fieldNotes={fieldNotes} />
      {!folded && kids.map((k) => (
        <TaskGroup key={taskKey(k)} task={k} childrenOf={childrenOf} dot={dot}
          progressOf={progressOf} depth={depth + 1} seen={path}
          // Handed on, so a subtask is draggable wherever this component is —
          // and with the run it belongs to, which is THIS row. The Completed
          // pane passes no `drag` at all and so keeps handing on none.
          drag={drag} group={taskKey(task)}
          isCollapsed={isCollapsed} onCollapse={onCollapse}
          onToggle={onToggle} onRemove={onRemove} onOpen={onOpen} onAddSub={onAddSub}
          fieldNotes={fieldNotes} subFor={subFor} onSubShown={onSubShown} openKey={openKey} />
      ))}
      {!folded && adding && (
        <div className="task" style={indentStyle(indent + 1)}>
          <InlineCreate placeholder={tr('tasks.subtaskPlaceholder')} grow
            onSubmit={(v) => { onAddSub(task.uid, v); setAdding(false) }}
            onCancel={() => setAdding(false)} />
        </div>
      )}
    </div>
  )
}

/** A row that has started to leave: its height, measured as it starts, for
 *  fieldnotes.css's fold to start from (`--leave-h`), and `inert`, so the row
 *  is out of the tab order and the accessibility tree while it goes. */
function useLeaving(ref: RefObject<HTMLElement>, leaving: boolean) {
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    if (!leaving) {
      el.style.removeProperty('--leave-h')
      el.removeAttribute('inert')
      return
    }
    el.style.setProperty('--leave-h', `${el.getBoundingClientRect().height}px`)
    el.setAttribute('inert', '')
  }, [ref, leaving])
}

/** Indent a row by its depth in the tree. Level 0 keeps the pane's own gutter. */
const indentStyle = (depth: number) =>
  (depth > 0 ? { '--task-depth': depth } as CSSProperties : undefined)

function DayColumn({ date, isToday, open, done, overdue, dotOf, exitOf, onToggle, onOpen, onAdd,
  dragActive, onDropTask, onDragTask, fieldNotes }: {
  date: Date; isToday: boolean
  open: Task[]; done: Task[]; overdue: Task[]
  dotOf: (t: Task) => string | null | undefined
  /** How far a card ticked a moment ago is on its way out (see `Hold`). */
  exitOf: (t: Task) => 'hold' | 'leave' | undefined
  onToggle: (t: Task) => void; onOpen: (t: Task) => void
  onAdd: (summary: string) => void
  dragActive: boolean; onDropTask: () => void; onDragTask: (key: string | null) => void
  fieldNotes: boolean
}) {
  const { locale, t: tr } = useI18n()
  const [adding, setAdding] = useState(false)
  // dragover bubbles up from the cards, so entering a child re-asserts `over`.
  const [over, setOver] = useState(false)
  // A card on its way out is already done, so it is not counted.
  const count = [...overdue, ...open].filter((t) => !isDone(t)).length
  return (
    <div className={`day-col ${isToday ? 'today' : ''} ${over && dragActive ? 'drag-over' : ''}`}
      onDragOver={(e) => { if (!dragActive) return; e.preventDefault(); setOver(true) }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); onDropTask() }}>
      <div className="day-col-head">
        <span className="dow">{date.toLocaleDateString(locale, { weekday: 'short' })}</span>
        <span className="dnum">{date.getDate()}</span>
        {count > 0 && <span className="count">{count}</span>}
      </div>
      <div className="day-col-body">
        {overdue.length > 0 && (
          <>
            <div className="col-label label overdue">{tr('tasks.overdue')}</div>
            {overdue.map((t) => (
              <DayCard key={taskKey(t)} task={t} showDate dot={dotOf(t)} exit={exitOf(t)} onToggle={onToggle}
                onOpen={onOpen} onDrag={onDragTask} fieldNotes={fieldNotes} />
            ))}
            {open.length > 0 && <div className="col-label label">{tr('tasks.today')}</div>}
          </>
        )}
        {open.map((t) => (
          <DayCard key={taskKey(t)} task={t} dot={dotOf(t)} exit={exitOf(t)} onToggle={onToggle} onOpen={onOpen}
            onDrag={onDragTask} fieldNotes={fieldNotes} />
        ))}
        {open.length + overdue.length + done.length === 0 && !adding && (
          <div className="col-empty">—</div>
        )}
        {done.length > 0 && (
          <>
            <div className="col-label label">{tr('tasks.doneSection', { count: done.length })}</div>
            {done.map((t) => (
              <DayCard key={taskKey(t)} task={t} dot={dotOf(t)} onToggle={onToggle} onOpen={onOpen} onDrag={onDragTask}
                fieldNotes={fieldNotes} />
            ))}
          </>
        )}
        {adding ? (
          <div className="day-card">
            <InlineCreate placeholder={tr('common.task')} grow
              onSubmit={(v) => { onAdd(v); setAdding(false) }}
              onCancel={() => setAdding(false)} />
          </div>
        ) : (
          <button className="col-add" onClick={() => setAdding(true)}>{tr('tasks.colAdd')}</button>
        )}
      </div>
    </div>
  )
}

/** A task's priority tier as the rows name it, or nothing for none. */
function priTier(label: Task['priority_label']): 'high' | 'med' | 'low' | undefined {
  return label === 'high' ? 'high' : label === 'medium' ? 'med' : label === 'low' ? 'low' : undefined
}

function DayCard({ task, showDate, dot, exit, onToggle, onOpen, onDrag, fieldNotes }: {
  task: Task; showDate?: boolean; dot?: string | null
  /** Ticked a moment ago: `hold` while the marks draw, `leave` while it goes. */
  exit?: 'hold' | 'leave'
  onToggle: (t: Task) => void; onOpen: (t: Task) => void
  onDrag: (uid: string | null) => void
  fieldNotes: boolean
}) {
  const { locale, t: tr } = useI18n()
  const pri = task.priority_label
  const priClass = pri === 'high' ? 'pri-high' : pri === 'medium' ? 'pri-med' : pri === 'low' ? 'pri-low' : ''
  const done = task.completed || task.cancelled
  const timed = !!task.due && task.due.includes('T') && !task.due_is_date
  const tf = useTimeFormat()
  const box = useRef<HTMLDivElement>(null)
  useLeaving(box, exit === 'leave')
  return (
    // `data-pri` carries the tier to the row itself, for the sidebar layout's
    // tick (layout.css). An attribute rather than the `pri-*` classes, which
    // paint a background wherever they land.
    <div ref={box} className={`day-card ${done ? 'done' : ''} ${exit === 'leave' ? 'leaving' : ''}`}
      data-pri={priTier(pri)} draggable={!exit}
      onDragStart={(e) => {
        // The KEY, not the uid — the day column resolves it back to this row,
        // and a bare uid is first-wins across lists.
        onDrag(taskKey(task))
        e.dataTransfer.setData('text/plain', task.uid)  // Firefox needs data to start a drag
        e.dataTransfer.effectAllowed = 'move'
      }}
      onDragEnd={() => onDrag(null)}>
      <div className={`pri-bar ${priClass}`} />
      <button className={`check ${task.completed ? 'on' : ''}`}
        title={fieldNotes ? undefined : tr('tasks.toggleComplete')}
        aria-label={tr('tasks.toggleComplete')} aria-pressed={task.completed}
        onClick={() => onToggle(task)}><CheckInk seed={task.uid} />✓</button>
      {/* The role/tabIndex/keydown trio the calendar's task chip has: this is
          the card's only route to the editor, and a plain div with onClick
          left the check button as the sole thing a keyboard could reach. */}
      <div className="day-card-body" role="button" tabIndex={0}
        onKeyDown={(e) => {
          if (e.key !== 'Enter' && e.key !== ' ') return
          e.preventDefault()
          onOpen(task)
        }}
        onClick={() => onOpen(task)}>
        <div className="day-card-title">
          {dot !== undefined && <span className="list-dot" style={dot ? { background: dot } : undefined} />}
          {task.summary || tr('common.untitled')}
          {/* Won't-do too: a cancelled card is `.done`, which Field notes
              draws struck rather than lined through. */}
          <StrikeInk on={task.completed || task.cancelled} seed={task.uid} />
        </div>
        {/* `slippedFrom` in the gate as well as in the row: a deadline can be
            CLEARED while the remembered one survives (the sidecar route keeps
            `original_due` when `due` goes to null — see test_api.py), so a task
            with no date and no tags still has something to say here. The
            same goes for a deadline that moved (`movedFrom`). */}
        {(showDate || timed || slippedFrom(task) || movedFrom(task)
          || task.tags.length > 0) && (
          <div className="task-meta">
            {/* `!slippedFrom(task)` on both: a task carrying a remembered
                deadline hands its warn to the chip below, so a rescheduled row
                reads as one alarm on the date that matters rather than two on
                two dates. A task that has never slipped is coloured here
                exactly as it always was. */}
            {showDate && task.due && (
              <span className={`due ${
                !task.completed && !slippedFrom(task) ? 'overdue' : ''}`}>
                ◷ {fmtDue(task.due, task.due_is_date, tf, locale)}
              </span>
            )}
            {!showDate && timed && (
              <span className={`due ${isOverdue(task.due, task.due_is_date)
                && !task.completed && !slippedFrom(task) ? 'overdue' : ''}`}>
                {fmtClock(task.due!, tf, locale)}
              </span>
            )}
            <WasDue task={task} done={task.completed || task.cancelled} />
            {task.tags.map((tg) => <span key={tg} className="chip">#{tg}</span>)}
          </div>
        )}
      </div>
    </div>
  )
}

function TaskRow({ task, depth = 0, dot, progress, collapsed, onCollapse,
  onToggle, onRemove, onOpen, onAddSub, open = false, fieldNotes }: {
  task: Task
  /** Depth in the tree; 0 is a top-level row. Drives the indent only. */
  depth?: number
  dot?: string | null
  // Derived from the tasks on hand, not read off the DTO — see `progressOf`.
  progress?: Progress
  /** Undefined when the row has no children to hide. */
  collapsed?: boolean
  onCollapse?: (next: boolean) => void
  onToggle: (t: Task) => void; onRemove: (t: Task) => void
  onOpen: (t: Task) => void; onAddSub?: () => void
  /** Open in the split's pane beside the list. */
  open?: boolean
  fieldNotes: boolean
}) {
  const { locale, t: tr } = useI18n()
  const pri = task.priority_label
  const priClass = pri === 'high' ? 'pri-high' : pri === 'medium' ? 'pri-med' : pri === 'low' ? 'pri-low' : ''
  const label = task.summary || tr('common.untitled')
  const tf = useTimeFormat()
  return (
    <div className={`task ${depth > 0 ? 'sub' : ''} ${task.completed || task.cancelled ? 'done' : ''}`}
      data-pri={priTier(pri)} data-open={open ? '' : undefined} style={indentStyle(depth)}>
      <div className={`pri-bar ${priClass}`} />
      {/* The twisty holds its column whether or not the row has children, so a
          tree of mixed rows keeps one straight edge down the left. */}
      {collapsed === undefined ? <span className="twisty-gap" /> : (
        <button className={`twisty ${collapsed ? '' : 'open'}`}
          aria-expanded={!collapsed}
          title={fieldNotes ? undefined : collapsed
            ? tr('tasks.showSubtasks', { task: label })
            : tr('tasks.hideSubtasks', { task: label })}
          aria-label={collapsed
            ? tr('tasks.showSubtasks', { task: label })
            : tr('tasks.hideSubtasks', { task: label })}
          onClick={() => onCollapse?.(!collapsed)}>›<IconInk icon="right" /></button>
      )}
      <button className={`check ${task.completed ? 'on' : ''}`}
        title={fieldNotes ? undefined : tr('tasks.toggleComplete')}
        aria-label={tr('tasks.toggleComplete')} aria-pressed={task.completed}
        onClick={() => onToggle(task)}><CheckInk seed={task.uid} />✓</button>
      {/* Keyboard-openable, like the calendar's chips and DayPopover's rows.
          Tabbing through a row reached the twisty, the checkbox, "+ sub" and
          "✕" — every control but the one that opens the task, and for an
          undated task this row is the only place in the app it can be opened
          from at all. The closed month-grid finding named `.task-body` as the
          same shape; its fix stopped at the calendar. */}
      {/* `data-task-key` is how focus finds this row again after the split's
          pane closes. */}
      <div className="task-body" style={{ cursor: 'pointer' }} role="button" tabIndex={0}
        data-task-key={taskKey(task)} aria-current={open ? 'true' : undefined}
        onKeyDown={(e) => {
          if (e.key !== 'Enter' && e.key !== ' ') return
          e.preventDefault()
          onOpen(task)
        }}
        onClick={() => onOpen(task)}>
        <div className="task-title">
          {dot !== undefined && <span className="list-dot" style={dot ? { background: dot } : undefined} />}
          {label} {task.cancelled && <span className="chip">{tr('tasks.wontDo')}</span>}
          {/* Its own chip beside won't-do rather than sharing one. They are the
              two non-completions and the whole point is that they read
              differently: one is a verdict, the other is "not now". */}
          {task.parked && <span className="chip">{tr('tasks.parkedChip')}</span>}
          <StrikeInk on={task.completed || task.cancelled} seed={task.uid} />
        </div>
        {(task.due || slippedFrom(task) || movedFrom(task) || progress
          || task.tags.length > 0) && (
          <div className="task-meta">
            {task.due && (
              <span className={`due ${isOverdue(task.due, task.due_is_date)
                && !task.completed && !slippedFrom(task) ? 'overdue' : ''}`}>
                ◷ {fmtDue(task.due, task.due_is_date, tf, locale)}
              </span>
            )}
            <WasDue task={task} done={task.completed || task.cancelled} />
            {progress && (
              <span className="child-progress">{progress.done}/{progress.total}</span>
            )}
            {task.tags.map((tg) => <span key={tg} className="chip">#{tg}</span>)}
          </div>
        )}
      </div>
      <div className="task-actions">
        {onAddSub && (
          <button onClick={onAddSub} title={fieldNotes ? undefined : tr('tasks.addSubtask')}
            aria-label={fieldNotes ? tr('tasks.addSubtask') : undefined}>
            {tr('tasks.addSubtaskShort')}
          </button>
        )}
        <button className="danger" onClick={() => onRemove(task)}
          title={fieldNotes ? undefined : tr('common.delete')}
          aria-label={fieldNotes ? tr('common.delete') : undefined}>
          {tr('tasks.deleteShort')}
        </button>
      </div>
    </div>
  )
}

function QuickAdd({ onSubmit, onExpand, defaultList, lists, fieldNotes }: {
  onSubmit: (listId: string, v: string) => void
  // Opens the full single-task form, carrying whatever is typed here and the
  // list selected here. Enter still creates outright — that's the fast path,
  // and the button ("New…") is the way to reach a task's other properties.
  onExpand: (listId: string, v: string) => void
  defaultList: string
  // When provided (combined view), a compact picker chooses the target list;
  // otherwise the single focused list is implied.
  lists?: List[]
  fieldNotes: boolean
}) {
  const tr = useT()
  const [v, setV] = useState('')
  const [listId, setListId] = useState(defaultList)
  // Keep the target valid as the visible set changes (a hidden/deleted list
  // shouldn't stay selected); fall back to the current default.
  useEffect(() => {
    if (lists && !lists.some((l) => l.id === listId)) setListId(defaultList)
  }, [lists, defaultList, listId])
  const target = lists ? listId : defaultList
  const go = () => { if (v.trim() && target) { onSubmit(target, v.trim()); setV('') } }
  return (
    <div className="quickadd">
      <input className="input" placeholder={tr('tasks.quickAddPlaceholder')} value={v}
        onChange={(e) => setV(e.target.value)}
        onKeyDown={(e: KeyboardEvent) => { if (e.key === 'Enter') go() }} />
      {lists && lists.length > 1 && (
        <InkSelect className="input quickadd-list" value={listId}
          title={fieldNotes ? undefined : tr('tasks.quickAddList')}
          aria-label={fieldNotes ? tr('tasks.quickAddList') : undefined}
          onChange={(e) => setListId(e.target.value)}>
          {lists.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
        </InkSelect>
      )}
      {/* Labelled with an ellipsis because it opens the form rather than
          creating outright — Enter in the field is the instant path. */}
      <button className="btn" title={fieldNotes ? undefined : tr('tasks.openFullForm')}
        onClick={() => { onExpand(target, v.trim()); setV('') }}>{tr('tasks.newEllipsis')}</button>
    </div>
  )
}

function InlineCreate({ placeholder, onSubmit, onCancel, grow }: {
  placeholder: string; onSubmit: (v: string) => void; onCancel: () => void; grow?: boolean
}) {
  const [v, setV] = useState('')
  return (
    <div className={grow ? '' : 'side-add'} style={grow ? { flex: 1 } : undefined}>
      <input className="input" autoFocus placeholder={placeholder} value={v}
        onChange={(e) => setV(e.target.value)}
        onBlur={() => { if (!v.trim()) onCancel() }}
        onKeyDown={(e: KeyboardEvent) => {
          if (e.key === 'Enter' && v.trim()) onSubmit(v.trim())
          if (e.key === 'Escape') onCancel()
        }} />
    </div>
  )
}

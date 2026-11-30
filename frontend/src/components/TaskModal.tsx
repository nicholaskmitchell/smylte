// The single-task form, lifted out of TasksView so the calendar can open it
// too. Nothing about it was TasksView's — it takes props and hands back
// callbacks — but while it lived in that file, editing a task was something
// only the tasks tab could do.
//
// `dateOut` comes with it: it is the form's own rule for what a date+time pair
// looks like on the wire, and TasksView imports it back for the day-column
// drag, which reschedules through the same rule.

// The form itself is `TaskForm`, a fragment with no frame of its own, so the
// modal and the split pane (TaskPane) are two wrappers round one set of fields
// and one set of rules. The head and the layer belong to the wrapper: they are
// the part that differs.

import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type KeyboardEvent } from 'react'
import { useEscape, useFieldNotes, useSegmentThumb } from '../hooks'
import { useLayer } from '../layers'
import type { CreateTaskBody, List, Task } from '../api'
import {
  dayKey, hasZone, instantFromLocal, sameValue, toLocalInput, wouldRemember,
} from '../util'
import { fmtDue, inputLang } from '../time'
import { useTimeFormat } from '../timeformat'
import { blankValues, bodyFrom, FIELDS, type RowValues } from './AddMultipleModal'
import { useI18n, useT } from '../i18n'
import { NO_REMINDER, ReminderField } from './ReminderField'
import { IconInk, TabInk } from './Marks'

/**
 * A date+time pair as the wire should carry it.
 *
 * A bare date stays all-day. A timed value is sent as a naive local string —
 * which is what the app's own writes are — *unless* the property it replaces was
 * anchored to a zone by another CalDAV client, in which case the instant goes
 * instead so the server can put it back in that zone. Sending the naive string
 * there dropped the TZID and silently moved the deadline to the viewer's
 * wall clock: `DUE;TZID=Europe/Berlin:20260810T093000` came back as
 * `DUE:20260810T033000` for a reader in New York.
 */
export const dateOut = (date: string, time: string, original: string | null | undefined) => {
  if (!date) return null
  if (!time) return date
  return hasZone(original) ? instantFromLocal(date, time) : `${date}T${time}`
}


/**
 * Everything the form holds, for a caller that keeps it across a remount: the
 * Tasks view hands it back when the same task opens as the pane after the
 * modal, or the other way round, so typing survives the window crossing the
 * split's width. `base` is the baseline the fields are compared against, so a
 * restored form is unsaved exactly when the one it replaced was. `rebased` is
 * the last `rebase` the form applied (or mounted with), so a form restored
 * after a bump its draft has not seen (a move re-keys it in the same render)
 * applies that bump.
 */
export type TaskDraft = {
  summary: string
  notes: string
  reminder: number | null
  vals: RowValues
  start: RowValues
  base: Task | null
  movedNow: boolean
  rebased: number
}

export type TaskFormProps = {
  task: Task | null
  lists: List[]
  defaultList: string
  initialTitle?: string
  onClose: () => void
  onCreate: (listId: string, body: CreateTaskBody) => void
  /** `moveTo` is the list the owner picked, when it is not the one the task
   *  is in. It is not part of the PATCH: a list is a CalDAV collection, so the
   *  caller moves the task (`moveTask` in data.tsx) once the edit has landed. */
  onSave: (patch: Record<string, unknown>, moveTo?: string) => void
  /** "Notify me N minutes before", in minutes, or -1 to clear it. Its own
   *  callback because it is not a wire property and does not belong in the
   *  PATCH body. Optional: a caller that has nowhere to put it simply does
   *  not offer the change rather than failing. */
  onReminderChange?: (minutes: number) => void
  /** Set the task aside without finishing it, or bring it back. Its own
   *  callback for the reason `onReminderChange` has one — parked is app-only
   *  and does not belong in the PATCH body — and optional for the same reason
   *  too: a caller with nowhere to put it does not offer the control.
   *
   *  This is the first status-shaped affordance the editor has ever had. Won't-do
   *  sits beside it because the API has offered it since the beginning with no
   *  way to reach it from the app at all, and the two only make sense as a
   *  pair: parking is what the owner reaches for INSTEAD of cancelling, and a
   *  choice with one option visible is not a choice. */
  onPark?: (parked: boolean) => void
  /** Forget the deadline this task was moved off. Its own callback for the
   *  reason `onPark` has one — `original_due` is app-only and does not belong
   *  in the PATCH body — and optional for the same reason too: a caller with
   *  nowhere to send it simply does not offer the control, and the date is
   *  still shown.
   *
   *  Forgetting is the ONLY edit offered. The date is a record of something
   *  that happened, written once by the server when a passed deadline was
   *  rescheduled; a form field for it would let the owner type a missed
   *  deadline that never existed, and the line would stop being evidence. But
   *  it does have to be forgettable, or one badly corrected date annotates the
   *  task for good. */
  onForgetOriginalDue?: () => void
  /** Say why the REMEMBERED deadline was left: the deadline itself moved, or
   *  the owner was late. Immediate and app-only, like `onForgetOriginalDue`
   *  beside it, and optional for the same reason. A deadline this form is
   *  about to leave needs no callback: that answer rides in the PATCH as
   *  `deadline_moved`, because the record it classifies doesn't exist until
   *  the save lands. */
  onDeadlineMoved?: (moved: boolean) => void
  onDelete: () => void
  onMultiple: (listId: string, summary: string) => void
  /** Close the editor and open the inline subtask field under this task's row.
   *  Optional: Tasks passes it under Field notes, where a touchscreen row shows
   *  no "+ sub" of its own. Closes without asking, as Park and Delete do. */
  onAddSub?: () => void
  /** The prefix of the title, reminder and notes ids. A second form open at
   *  once (the pane beside the create modal) needs ids of its own. */
  idPrefix?: string
  /** Called in a layout effect whenever `unsaved` changes, so a wrapper can hand
   *  it to `useLayer` and to its own close rules before anything reads it. */
  onUnsaved?: (u: boolean) => void
  /** Bumped by the caller after a save resolved true. The form then takes the
   *  task as it now is for its baseline, and leaves what is typed alone. */
  rebase?: number
  /** Start from this instead of the task's own values. */
  draft?: TaskDraft
  /** Called in an effect whenever any piece of the form's state changes. */
  onDraft?: (d: TaskDraft) => void
  /** The pane's Save: it says it is not needed while nothing has changed, and
   *  ignores presses then. The modal closes on Save, so it never needs this. */
  saveAware?: boolean
  /** A Save from this form is still in flight (the pane's): Save, Park, Won't
   *  do, Delete, Add subtask and the late/moved answer ignore presses, and with
   *  `saveAware` say so, and the fields are read-only, until it has been
   *  answered. */
  busy?: boolean
}

/**
 * The single-task form, for both creating and editing — one property table and
 * one layout, so "add a task" and "edit a task" are the same form in two modes.
 * `task === null` means creating: the list picker chooses where it lands and
 * the footer offers the route to the bulk composer instead of Delete. Editing,
 * the same picker moves the task (`onSave`'s `moveTo`).
 *
 * A fragment, in the order the modal has always shown it: the wrapper supplies
 * the frame and the head. Editing, what the fields are compared against is
 * `base`, the task as it was when the form opened (or last saved: `rebase`),
 * never the `task` prop, which is live. A refetch that renames the task under
 * an open form would otherwise make the next Save send the old title back
 * over the rename, because the fields would look edited against it.
 */
export function TaskForm({ task, lists, defaultList, initialTitle, onClose, onCreate, onSave, onDelete, onMultiple, onReminderChange, onPark, onForgetOriginalDue, onDeadlineMoved, onAddSub, idPrefix = 'task', onUnsaved, rebase = 0, draft, onDraft, saveAware, busy }: TaskFormProps) {
  const creating = task === null
  const fieldNotes = useFieldNotes()
  const { lang: uiLang, locale } = useI18n()
  const tf = useTimeFormat()
  const lang = inputLang(tf, uiLang)
  const tr = useT()
  const [base, setBase] = useState<Task | null>(() => draft?.base ?? task)
  const [summary, setSummary] = useState(draft ? draft.summary : task?.summary || initialTitle || '')
  const [notes, setNotes] = useState(draft ? draft.notes : task?.notes || '')
  // Every other property lives in the same bag the bulk composer uses, and is
  // rendered by the same FIELDS table — one form at two multiplicities. Date
  // and time stay separate slots so an all-day due survives a save as a bare
  // date instead of silently becoming a timed midnight due.
  const initialFrom = (t: Task | null): RowValues => {
    const hasTime = !!t?.due && !t.due_is_date && t.due.includes('T')
    const startHasTime = !!t?.start && t.start.includes('T')
    return {
      ...blankValues(t?.list || defaultList),
      priority: t?.priority_label ?? 'none',
      dueDate: t?.due ? dayKey(t.due) : '',
      dueTime: hasTime ? toLocalInput(t!.due!).slice(11, 16) : '',
      startDate: t?.start ? dayKey(t.start) : '',
      startTime: startHasTime ? toLocalInput(t!.start!).slice(11, 16) : '',
      tags: t?.tags ?? [],
    }
  }
  // The reminder is not a wire property, so it is not in RowValues and does not
  // ride in the PATCH body — it has its own endpoint (api.setTaskReminder), for
  // the reason api.ts gives: a PATCH would PUT the VTODO back and move its etag,
  // making every other CalDAV client re-fetch a resource that did not change.
  const [reminder, setReminder] = useState<number | null>(
    draft ? draft.reminder : task?.notify_minutes_before ?? null)
  const [start, setStart] = useState<RowValues>(() => draft?.start ?? initialFrom(base))
  const [vals, setVals] = useState<RowValues>(() => draft?.vals ?? start)
  // Every value here has round-tripped through a lossy form representation, so
  // resending an unchanged field rewrites a property another CalDAV client
  // authored. Compared against the opening values rather than tracked as
  // "touched": a field edited and then put back is unchanged, and sending it
  // would quantise a PRIORITY:3 the four-way picker can only render as "high".
  const changed = (...keys: (keyof RowValues)[]) =>
    keys.some((k) => !sameValue(vals[k], start[k]))
  const patch = (p: Partial<RowValues>) => setVals((v) => ({ ...v, ...p }))

  // LATE, OR DID THE DEADLINE MOVE? Asked when the date field leaves a
  // deadline that has passed, because that is when the server will remember
  // the date being left (`wouldRemember`), and the two answers record it
  // differently. Late is the default: it is the reading the app makes when
  // nobody says otherwise (the triage strip, a drag across the day columns),
  // and the one that can't quietly erase a miss.
  const leaving = !creating && wouldRemember(base!) && changed('dueDate', 'dueTime')
  const [movedNow, setMovedNow] = useState(draft?.movedNow ?? false)
  // What the block under the date field is about: the deadline this form is
  // leaving, or else the one the task already remembers. A leave wins, since
  // the server will replace a moved record with whatever this save records.
  // A remembered date equal to `due` is a deadline moved and moved back, and
  // says nothing. The saved record is the live one (it is what the server
  // holds now, and answering it is immediate); the leave is the baseline's.
  const why = creating ? null
    : leaving
      ? { iso: base!.due!, isDate: base!.due_is_date, moved: movedNow, saved: false }
      : task.original_due && task.original_due !== task.due
        ? { iso: task.original_due, isDate: task.original_due_is_date,
            moved: task.original_due_moved, saved: true }
        : null
  // Ignored while a Save is in flight, like the form's other controls: its
  // rebase would drop an answer given meanwhile.
  const choose = (moved: boolean) => {
    if (!why || busy) return
    if (why.saved) onDeadlineMoved?.(moved)
    else setMovedNow(moved)
  }
  // A saved record is answered only while the date field is untouched.
  // Reclassifying it can make the edit in the field a leave (a moved record
  // gives way to the next miss), and the block would then switch to another
  // date under the click. With the date changed, the record is still shown,
  // and the field's own question, if there is one, is the one asked.
  const canAnswer = !!why && (!why.saved || (!!onDeadlineMoved && !changed('dueDate', 'dueTime')))
  const whyRef = useRef<HTMLDivElement>(null)
  useSegmentThumb(whyRef, why?.moved ? 1 : 0, canAnswer)

  // The list picker in both modes. Editing, it MOVES the task: a list is a
  // CalDAV collection and PATCH doesn't change one, so a changed list is
  // handed to the caller beside the patch rather than inside it. Notes keeps
  // its full-width textarea either way — the composer's one-line notes input
  // is a density concession a single-task form needn't make.
  const props = FIELDS.filter((f) => f.key !== 'notes')
  const listId = vals.listId || defaultList
  const moveTo = !creating && vals.listId && vals.listId !== base!.list ? vals.listId : undefined

  // Whether closing would throw away input, which is what Back asks about.
  // Creating, anything typed counts, the title QuickAdd handed over included,
  // because QuickAdd empties its own box on the hand-off; editing, anything
  // Save would send.
  const unsaved = (creating ? summary.trim() !== '' : summary !== (base!.summary || ''))
    || notes !== (base?.notes || '')
    || changed(...(Object.keys(start) as (keyof RowValues)[]))
    || reminder !== (base?.notify_minutes_before ?? null)

  // What the last Save sent, for the rebase further down to tell it from what was
  // typed after it.
  const sentRef = useRef<{
    summary: string; notes: string; reminder: number | null; vals: RowValues
  } | null>(null)

  // Creating omits empty fields (bodyFrom's rule — the backend treats a missing
  // key as "leave unset"); editing sends explicit nulls, which is how a value
  // gets cleared.
  const submit = () => {
    if (creating) {
      if (!summary.trim()) return
      const body = bodyFrom(summary.trim(), { ...vals, notes })
      // Carried in the create body rather than sent afterwards: the server
      // applies it once the uid exists, so there is no window in which the task
      // is on screen without the reminder the owner just set.
      if (reminder !== null) body.notify_minutes_before = reminder
      onCreate(listId, body)
      onClose()
      return
    }
    if (busy || (saveAware && !unsaved)) return
    // Omit anything unchanged: the backend treats an absent key as "leave
    // unset", so a rename rewrites the summary and nothing else.
    const body: Record<string, unknown> = {}
    if (summary !== (base!.summary || '')) body.summary = summary
    if (notes !== (base!.notes || '')) body.notes = notes
    if (changed('priority')) body.priority = vals.priority
    if (changed('dueDate', 'dueTime')) body.due = dateOut(vals.dueDate, vals.dueTime, base!.due)
    if (changed('startDate', 'startTime')) {
      body.start = dateOut(vals.startDate, vals.startTime, base!.start)
    }
    if (changed('tags')) body.tags = vals.tags
    // Only with the date it explains, and only when it says something: false
    // is what the server assumes.
    if (leaving && movedNow) body.deadline_moved = true
    // -1 rather than null: 0 is a real lead ("tell me at the moment itself"),
    // so the clear cannot borrow falsiness. Only sent when it actually changed,
    // so an unrelated rename does not write the sidecar.
    if (reminder !== (base!.notify_minutes_before ?? null)) {
      onReminderChange?.(reminder === null ? NO_REMINDER : reminder)
    }
    sentRef.current = { summary, notes, reminder, vals }
    onSave(body, moveTo)
  }

  // A save that landed makes the task as it now is (`task`, the settled live
  // row) the baseline, and carries forward every field that holds no input of
  // its own: one still at the old baseline (changed elsewhere, or not at all)
  // and one holding what was sent (the server may have normalised it) both
  // take the row's value. Only a field typed in while the save was in flight
  // keeps what is in it, and stays unsaved, correctly. Moving the baseline
  // alone left a field renamed elsewhere looking edited here, and the next
  // Save sent the old value back over the other client's change.
  //
  // Only here, never as the live row changes. A remote change while the form
  // is open leaves the baseline alone, which is safe: the untouched field shows
  // its old value, but nothing is unsaved and Save leaves it out. Following the
  // row would misfire on the optimistic paint: a failed save rolls the painted
  // fields back (`patchLocal` of the keys it painted), and a follower would take
  // the typed values for untouched ones and throw them away. The first value is
  // the one the form mounted with, which is not a change, unless the form
  // mounted from a draft that has not seen it.
  //
  // The reminder carries only from the old baseline. It is not in the PATCH, but
  // the pane waits for its own write before it rebases, so the row carries one
  // just sent and it reads saved. One whose write failed is back on the row as
  // it was, so it stays as typed and reads unsaved, for a retry.
  const rebased = useRef(draft?.rebased ?? rebase)
  useEffect(() => {
    if (!rebase || rebase === rebased.current || !task) return
    rebased.current = rebase
    const saved = sentRef.current
    const now = initialFrom(task)
    const carry = <T,>(cur: T, old: T, sent: T | undefined, next: T) =>
      (cur === old || (!!saved && cur === sent) ? next : cur)
    const nextSummary = carry(summary, base!.summary || '', saved?.summary, task.summary || '')
    const nextNotes = carry(notes, base!.notes || '', saved?.notes, task.notes || '')
    const nextReminder = reminder === (base!.notify_minutes_before ?? null)
      ? task.notify_minutes_before ?? null : reminder
    const untouched = (k: keyof RowValues) =>
      sameValue(vals[k], start[k]) || (!!saved && sameValue(vals[k], saved.vals[k]))
    const nextVals: RowValues = {
      ...vals, ...Object.fromEntries((Object.keys(start) as (keyof RowValues)[])
        .filter(untouched).map((k) => [k, now[k]])),
    }
    setSummary(nextSummary)
    setNotes(nextNotes)
    setReminder(nextReminder)
    setVals(nextVals)
    setBase(task)
    setStart(now)
    setMovedNow(false)
    sentRef.current = null
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rebase])

  // A layout effect, so the wrapper's `useLayer` holds the value before the
  // screen paints: Back blurs a field and reads `unsaved` at once (layers.ts),
  // and a passive effect left it one render behind, so Back closed a form a
  // blur had just made unsaved without asking.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useLayoutEffect(() => { onUnsaved?.(unsaved) }, [unsaved])

  // The first run is the state the form opened with, which a caller that
  // already holds a draft (or none) has no use for; StrictMode runs it twice,
  // so "first" is judged by whether anything differs from the last one sent.
  const sent = useRef<TaskDraft | null>(null)
  useEffect(() => {
    const d: TaskDraft = {
      summary, notes, reminder, vals, start, base, movedNow, rebased: rebased.current,
    }
    const last = sent.current
    sent.current = d
    if (!last || (Object.keys(d) as (keyof TaskDraft)[]).every((k) => d[k] === last[k])) return
    onDraft?.(d)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [summary, notes, reminder, vals, start, base, movedNow])

  return (
    <>
      {/* Title and notes are the two controls FIELDS doesn't render, so they
          carry their own htmlFor/id pair — only one form is ever open per
          prefix. Read-only rather than disabled while a Save is in flight, so
          the field with focus keeps it. */}
      <div className="field">
        <label className="label" htmlFor={`${idPrefix}-title`}>{tr('taskModal.title')}</label>
        <input id={`${idPrefix}-title`} className="input" value={summary} autoFocus={creating}
          readOnly={busy}
          onChange={(e) => setSummary(e.target.value)}
          onKeyDown={(e: KeyboardEvent) => { if (e.key === 'Enter') submit() }} />
      </div>
      <div className="task-props">
        {props.map((f) => (
          <div key={f.key} className={`task-prop prop-${f.key}`}>
            <label className="label">{tr(f.label)}</label>
            <span className="task-prop-controls">
              {/* One form, one of each control, so nothing needs telling
                  apart: the field's own name is the whole accessible name. */}
              {f.render(vals, patch,
                { lists, disabled: !!busy, lang, t: tr, scope: (n) => n })}
            </span>
          </div>
        ))}
      </div>
      {/* What a move takes with it, said before Save rather than found out
          after: a task's subtasks go with it, and a subtask leaves its
          parent behind (`service.move_task`). Nothing to say for a task
          that is neither. */}
      {/* One block, not a paragraph each: a `<p>` keeps its default margins
          inside the dialog's flex column, which spaced two sentences about
          one move 36px apart. */}
      {!fieldNotes && moveTo && !creating && (task.children.length > 0 || task.parent) && (
        <div className="hintline">
          {[task.children.length > 0 && tr('taskModal.moveTakesSubtasks'),
            task.parent && tr('taskModal.moveLeavesParent')].filter(Boolean).join(' ')}
        </div>
      )}
      {/* WHAT IT WAS PROMISED FOR, under the date field that replaced it.
          `original_due` is the deadline this task was moved off after that
          deadline had already passed — the fact rescheduling used to destroy,
          because DUE holds one value and writing a new one leaves nothing
          saying the old one was ever missed.

          A LINE, NOT A FIELD. There is no control to edit it with, on
          purpose: the server writes it once, from something that actually
          happened, and a picker here would let a missed deadline be invented.
          The only act offered is forgetting it.

          Never while creating — a task that does not exist yet has missed
          nothing — and suppressed when it matches what is in the date field,
          which is what a deadline moved and moved back looks like.

          WHY IT WAS LEFT is the one thing the owner can say about it, and
          only the owner can: a missed deadline and a deadline that moved both
          leave DUE on a new date. The pair also appears while the date field
          is leaving a passed deadline, before anything is remembered, since
          that is when the question is real (see `why` above). Answering a
          saved record is immediate, like Clear. Answering a leave goes with
          Save. */}
      {why && (
        <div className="field original-due">
          <span className="hintline">
            {tr('taskModal.originalDue', {
              date: fmtDue(why.iso, why.isDate, tf, locale),
            })}
          </span>
          {canAnswer && (
            <div className="view-tabs due-why" ref={whyRef} role="group"
              aria-label={tr('taskModal.dueWhy')}
              style={{ '--n': 2, '--i': why.moved ? 1 : 0 } as CSSProperties}>
              <button type="button" className={`view-tab ${why.moved ? '' : 'active'}`}
                aria-pressed={!why.moved} aria-disabled={saveAware && busy ? 'true' : undefined}
                onClick={() => choose(false)}>
                {tr('taskModal.dueLate')}<TabInk />
              </button>
              <button type="button" className={`view-tab ${why.moved ? 'active' : ''}`}
                aria-pressed={why.moved} aria-disabled={saveAware && busy ? 'true' : undefined}
                onClick={() => choose(true)}>
                {tr('taskModal.dueMovedChoice')}<TabInk />
              </button>
            </div>
          )}
          {/* A link rather than a button, the call `.linklike` exists for:
              it finishes a line of prose and a button there would read as
              this form's main action, which is Save. Only on a saved
              record: there is nothing to forget until the save lands. */}
          {why.saved && onForgetOriginalDue && (
            <button className="linklike" onClick={onForgetOriginalDue}>
              {tr('taskModal.forgetOriginalDue')}
            </button>
          )}
        </div>
      )}
      <div className="field reminder-row">
        <label className="label" htmlFor={`${idPrefix}-reminder`}>{tr('reminder.label')}</label>
        <ReminderField id={`${idPrefix}-reminder`} value={reminder} onChange={setReminder}
          disabled={busy} />
      </div>
      <div className="field">
        <label className="label" htmlFor={`${idPrefix}-notes`}>{tr('taskModal.notes')}</label>
        <textarea id={`${idPrefix}-notes`} className="input" rows={3} value={notes}
          readOnly={busy}
          onChange={(e) => setNotes(e.target.value)} />
      </div>
      {/* Not while creating: neither answer means anything about a task that
          does not exist yet, and a form offering "not now" before the thing
          has been written once is asking a question with no subject. */}
      {!creating && onPark && (
        <div className="modal-actions task-lifecycle">
          <button className="btn ghost"
            aria-disabled={saveAware && busy ? 'true' : undefined}
            onClick={() => { if (busy) return; onPark(!task.parked) }}>
            {tr(task.parked ? 'tasks.unpark' : 'tasks.park')}
          </button>
          {!task.cancelled && (
            <button className="btn ghost"
              aria-disabled={saveAware && busy ? 'true' : undefined}
              onClick={() => { if (busy) return; onSave({ status: 'CANCELLED' }) }}>
              {tr('tasks.wontDoAction')}
            </button>
          )}
          <span className="spacer" />
          {/* Kept under Field notes: what parking does outside Smylte (other
              apps still show it) is a consequence, not an explanation. */}
          <span className="hintline">
            {tr(task.parked ? 'tasks.parkedHint' : 'tasks.parkHint')}
          </span>
        </div>
      )}
      <div className="modal-actions">
        {creating ? (
          <button className="btn ghost" onClick={() => onMultiple(listId, summary)}>
            {tr('taskModal.addMultiple')}
          </button>
        ) : (
          <button className="btn ghost"
            aria-disabled={saveAware && busy ? 'true' : undefined}
            onClick={() => { if (busy) return; onDelete() }}>
            {tr('common.delete')}
          </button>
        )}
        {!creating && onAddSub && (
          <button className="btn ghost"
            aria-disabled={saveAware && busy ? 'true' : undefined}
            onClick={() => { if (busy) return; onAddSub() }}>
            {tr('tasks.addSubtask')}
          </button>
        )}
        <span className="spacer" />
        <button className="btn" onClick={submit} disabled={creating && !summary.trim()}
          aria-disabled={saveAware && (busy || !unsaved) ? 'true' : undefined}>
          {creating ? tr('common.add') : tr('common.save')}
        </button>
      </div>
    </>
  )
}

/**
 * The single-task form in its modal, for both creating and editing. The head,
 * the scrim and the layer are the modal's; the fields are `TaskForm`'s.
 */
export function TaskModal({ task, ...form }: Omit<TaskFormProps,
  'idPrefix' | 'saveAware'>) {
  const creating = task === null
  const tr = useT()
  // Whether the form holds input, as the form reports it, for `useLayer`.
  const [unsaved, setUnsaved] = useState(false)

  // Whether the press that started this click landed on the scrim itself.
  const scrimPress = useRef(false)

  // The modal contract every other dialog in the app keeps, and the app's
  // most-used dialog was the one that did not: with `aria-modal="true"`, no
  // focus trap and no keydown listener at all, a keyboard or screen-reader user
  // had no way out of it but the mouse.
  useEscape(form.onClose)

  // Back closes the form as Escape does, but asks first when that would throw
  // away what was typed.
  const dialogRef = useRef<HTMLDivElement>(null)
  useLayer(form.onClose, { unsaved, dialog: dialogRef })

  return (
    // Closes on a press AND release that both land on the scrim. A bare onClick
    // fires whenever the release lands here, so a text drag-select that began
    // inside the modal and finished outside it discarded the whole form.
    <div className="overlay"
      onMouseDown={(e) => { scrimPress.current = e.target === e.currentTarget }}
      onClick={(e) => {
        if (e.target === e.currentTarget && scrimPress.current) form.onClose()
        scrimPress.current = false
      }}>
      <div className="modal task-modal" ref={dialogRef} tabIndex={-1} role="dialog"
        aria-modal="true" aria-label={creating ? tr('taskModal.add') : tr('taskModal.edit')}
        onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <span className="modal-title">{creating ? tr('taskModal.add') : tr('taskModal.edit')}</span>
          <button className="icon-btn" onClick={form.onClose} aria-label={tr('common.close')}>✕<IconInk icon="close" /></button>
        </div>
        <TaskForm task={task} {...form}
          onUnsaved={(u) => { setUnsaved(u); form.onUnsaved?.(u) }} />
      </div>
    </div>
  )
}

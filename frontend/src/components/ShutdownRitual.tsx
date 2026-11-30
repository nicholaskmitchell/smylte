// The evening ritual: what happened, what follows you, and a line about how it
// went.
//
// The counterpart to `PlanRitual`, and deliberately the same shape — three
// steps, skippable, closable, a stepped overlay rather than an inline mode. The
// inline Review the tab already has is untouched and stays the cheap glance;
// this is the one you walk at the end, and the difference between them is that
// this one ASKS you things.
//
// The middle step is the whole reason it exists. Unfinished work already
// survives — the automatic carry moves it forward once — but "survives" is not
// the same as "decided about", and a list nobody decided about is the one that
// stops being read. Here each row is a question with three honest answers:
// tomorrow, a day you name, or off the plan. Leaving it alone is the fourth,
// costs nothing, and is what the carry is still there for.
//
// Nothing here scores the day. There is no percentage, no streak and no colour
// on the numbers — the same call the habit count makes, for the same reason: a
// surface that grades you is a surface you stop opening.

import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import type { DayEntry, Task } from '../api'
import { useEscape, useFieldNotes } from '../hooks'
import { useLayer } from '../layers'
import { useTimeFormat } from '../timeformat'
import { fmtClock, fmtDuration } from '../time'
import { taskKey } from '../order'
import { textDir } from '../util'
import { DateTimeInput } from './DateTimeInput'
import { CheckInk, IconInk } from './Marks'
import { useI18n } from '../i18n'
import { useT } from '../i18n'

// Catalogue KEYS, like `PlanRitual`'s — the order is the ritual's and the
// count is read off the array, so it stays an array.
const STEPS = ['shut.step.done', 'shut.step.follows', 'shut.step.reflect'] as const

/** How far ahead "a day you name" may reach.
 *
 *  A fortnight, matching the look-back's reach in the other direction. Long
 *  enough for "not this week, pick it up Monday" and short enough that this
 *  stays a shutdown rather than a planner for next month — which the Today tab
 *  deliberately is not. */
const ROLL_DAYS = 14

export function ShutdownRitual({
  day, entries, offPlan, planned, done, doneMinutes, unestimated, shutdownAt,
  reflection, decidedBefore = 0, renderRow, colorOf, isDone, titleOf, onRoll, onDrop,
  onReflect, onShutdown, onClose,
}: {
  day: string
  /** The day's live rows, in reading order. */
  entries: DayEntry[]
  /** Tasks finished today that were never on the plan. */
  offPlan: Task[]
  /** Minutes planned, and minutes of what got done. */
  planned: number
  doneMinutes: number
  /** How many rows are finished. */
  done: number
  /** How many of the day's rows its RECORD already shows as moved to another
   *  day or taken off the plan — the rows `entries` no longer holds. Read at
   *  mount: it is what makes "decided, not done" survive this dialog closing,
   *  a tab switch, or a reload, none of which the in-session count below can. */
  decidedBefore?: number
  /** How many rows carry no estimate — what the minutes are silent about. */
  unestimated: number
  shutdownAt: string | null
  reflection: string | null
  renderRow: (e: DayEntry) => ReactNode
  colorOf: (listId: string | null) => string | null
  /** Whether a row counts as finished. Lifted in rather than re-derived: a task
   *  row's doneness is its VTODO's, a note's and a habit's is the entry's own,
   *  and `TodayView.rowDone` is the one place that knows which. A second
   *  opinion here is how this list comes to disagree with the count above it. */
  isDone: (e: DayEntry) => boolean
  /** What a row reads as. Lifted in for the same reason `isDone` is: a task
   *  entry carries no title of its own — the VTODO's summary is the truth, and
   *  only the view that holds the tasks can resolve it. Deriving one here
   *  printed "(this task)" against every task row on the one screen whose whole
   *  job is deciding about them, which is how this came to be a prop. */
  titleOf: (e: DayEntry) => string
  onRoll: (e: DayEntry, to: string) => void
  onDrop: (e: DayEntry) => void
  onReflect: (text: string) => void
  onShutdown: () => void
  onClose: () => void
}) {
  const tr = useT()
  const [step, setStep] = useState(0)
  const scrimPress = useRef(false)
  useEscape(onClose)
  // Back closes it as ✕ does. The note commits on blur and again on unmount, so
  // closing keeps it, and there is nothing to ask about.
  const dialogRef = useRef<HTMLDivElement>(null)
  useLayer(onClose, { dialog: dialogRef })

  const unfinished = entries.filter((e) => !isDone(e))
  const last = step === STEPS.length - 1

  // How many rows the owner DECIDED about in this ritual — rolled to another
  // day, or dropped. `unfinished` empties either way: a rolled row leaves the
  // day entirely, so "nothing is unfinished" is true after moving everything to
  // tomorrow exactly as it is after ticking everything off, and step two said
  // "Everything on today is done. Nothing to carry." to a day where nothing had
  // been done and everything was being carried. The two exits are
  // indistinguishable from the list alone; this is what tells them apart.
  //
  // Held HERE rather than in `FollowsStep`, which unmounts when the owner steps
  // forward: a counter inside it would reset on Back and tell the lie again.
  //
  // SEEDED from the record, because this dialog unmounts too. The owner who
  // moved everything to tomorrow, closed, and came back at nine to add a
  // reflection — "allowed and expected", `DoneStep` says — reopened onto a
  // counter at zero and was told, twice, that everything was done. The stamps
  // that say otherwise (`rolled_to`, `dropped_at`) are on the wire and outlive
  // any session; `decidedBefore` is their count. Read ONCE, at mount: a roll
  // made here stamps the record optimistically as well as bumping this, and
  // reading the prop live would count it twice.
  const [decided, setDecided] = useState(decidedBefore)
  const decide = <T extends unknown[]>(fn: (...a: T) => void) => (...a: T) => {
    setDecided((n) => n + 1)
    fn(...a)
  }

  return (
    <div className="overlay"
      onMouseDown={(e) => { scrimPress.current = e.target === e.currentTarget }}
      onClick={(e) => {
        if (e.target === e.currentTarget && scrimPress.current) onClose()
        scrimPress.current = false
      }}>
      <div className="modal plan-ritual" ref={dialogRef} tabIndex={-1} role="dialog"
        aria-modal="true" aria-label={tr('shut.aria')} onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <span className="modal-title">{tr(STEPS[step])}</span>
          <span className="plan-step mono">
            {tr('plan.stepOf', { n: step + 1, total: STEPS.length })}
          </span>
          <button className="icon-btn" onClick={onClose}
            aria-label={tr('common.close')}>✕<IconInk icon="close" /></button>
        </div>

        {step === 0 && (
          <DoneStep entries={entries} offPlan={offPlan} planned={planned}
            done={done} doneMinutes={doneMinutes} unestimated={unestimated}
            decided={decided}
            shutdownAt={shutdownAt} renderRow={renderRow} colorOf={colorOf} />
        )}
        {step === 1 && (
          <FollowsStep day={day} unfinished={unfinished} titleOf={titleOf} decided={decided}
            onRoll={decide(onRoll)} onDrop={decide(onDrop)} />
        )}
        {step === 2 && (
          <ReflectStep reflection={reflection} onReflect={onReflect} />
        )}

        <div className="modal-actions plan-actions">
          {step > 0 && (
            <button className="btn ghost" onClick={() => setStep(step - 1)}>{tr('common.back')}</button>
          )}
          <span className="spacer" />
          {!last && (
            <button className="btn ghost" onClick={() => setStep(step + 1)}>{tr('plan.skip')}</button>
          )}
          {last ? (
            <button className="btn" onClick={onShutdown}>
              {shutdownAt ? tr('shut.done') : tr('shut.shutDown')}
            </button>
          ) : (
            <button className="btn" onClick={() => setStep(step + 1)}>{tr('plan.next')}</button>
          )}
        </div>
      </div>
    </div>
  )
}

/** Step one: what happened. */
function DoneStep({ entries, offPlan, planned, done, doneMinutes, unestimated,
  decided, shutdownAt, renderRow, colorOf }: {
  entries: DayEntry[]
  offPlan: Task[]
  planned: number
  done: number
  doneMinutes: number
  unestimated: number
  /** Rows moved or dropped — see the parent. What tells an emptied day from an
   *  empty one. */
  decided: number
  shutdownAt: string | null
  renderRow: (e: DayEntry) => ReactNode
  colorOf: (listId: string | null) => string | null
}) {
  const tr = useT()
  const fieldNotes = useFieldNotes()
  const { locale } = useI18n()
  const tf = useTimeFormat()
  // A day whose every row was moved or dropped. `entries` holds none of them
  // by design, so the count below would read "0 of 0 done" over "Nothing on
  // today" — the record of a day nothing was ever on, printed for a day the
  // owner just decided about row by row. One sentence that says what happened
  // instead, and the count line is left out: "0 of 0" is true of the live rows
  // and false of the day.
  const emptied = entries.length === 0 && decided > 0
  return (
    <div className="plan-body plan-scroll">
      {shutdownAt && (
        // Said here rather than on the button that opens this, because this is
        // where somebody who came back would look. Coming back is allowed and
        // expected — an evening thought belongs in the same reflection as the
        // rest — so the state is reported and nothing is refused.
        <p className="plan-hint">
          {tr('shut.alreadyShutdown', { time: fmtClock(shutdownAt, tf, locale) })}
        </p>
      )}
      {/* FACTUAL, and nothing more. No percentage, no ratio coloured against a
          target, no streak. The habit count three files away makes the same
          call and says why: a surface that grades you is a surface you stop
          opening, and this is the one you would be opening at the end of a hard
          day. */}
      {emptied ? (
        <p className="plan-hint">{tr('shut.nothingLeft')}</p>
      ) : (
        <p className="plan-hint">
          {tr('shut.doneCount', { done, total: entries.length })}
          {planned > 0 && tr('shut.plannedOf', {
            done: fmtDuration(doneMinutes), planned: fmtDuration(planned),
          })}
          {/* What the minutes are SILENT about, in the same words the day's own
              strip and the planning ritual use. Without it a day whose finished
              rows happened to be the unestimated ones reads "0m of 1h 20m
              planned" and looks like a day nothing happened on — which is the
              exact verdict this step is written to avoid. */}
          {planned > 0 && unestimated > 0 && tr('shut.unestimated', { count: unestimated })}
        </p>
      )}
      {entries.length > 0 && (
        <ul className="today-list">{entries.map(renderRow)}</ul>
      )}
      {offPlan.length > 0 && (
        <>
          {/* Usually the more interesting half, and the half a plan cannot
              know: work that happened without ever being planned. */}
          <div className="label section-label">{tr('shut.offPlan')}</div>
          <ul className="today-list" aria-label={tr('shut.offPlan')}>
            {offPlan.map((t) => (
              <li key={taskKey(t)} className="today-row">
                <span className="today-check-gap today-mark mono" role="img"
                  aria-label={tr('shut.doneMark')}>
                  {fieldNotes ? <CheckInk seed={taskKey(t)} /> : '✓'}
                </span>
                <span className="today-kind-mark" data-kind="task" role="img"
                  aria-label={tr('common.task')}>
                  <span className="today-kind-box" style={colorOf(t.list)
                    ? { background: colorOf(t.list)! } : undefined} />
                </span>
                <span className="today-title" dir={textDir(t.summary)}>
                  {t.summary || tr('common.untitled')}
                </span>
                <span className="today-meta">
                  <span className="today-due mono">{fmtClock(t.completed_at!, tf, locale)}</span>
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
      {/* "Nothing on today" is for a day that had nothing on it. An emptied
          day has its own sentence above. */}
      {entries.length === 0 && offPlan.length === 0 && !emptied && (
        <p className="empty">{tr('shut.nothingAtAll')}</p>
      )}
    </div>
  )
}

/** Step two: what follows you into tomorrow. */
function FollowsStep({ day, unfinished, titleOf, decided, onRoll, onDrop }: {
  day: string
  unfinished: DayEntry[]
  titleOf: (e: DayEntry) => string
  /** Rows moved or dropped in this ritual — see the parent. Nonzero means the
   *  list emptied because the owner DECIDED about it, not because it was done. */
  decided: number
  onRoll: (e: DayEntry, to: string) => void
  onDrop: (e: DayEntry) => void
}) {
  const tr = useT()
  const fieldNotes = useFieldNotes()
  const tomorrow = addDayKey(day, 1)
  // The floor for the date field, so the browser's own picker cannot offer a day
  // the server would refuse. The rule is enforced server-side regardless
  // (`roll_entry` will not move work backwards); this only stops the control
  // inviting it.
  const max = addDayKey(day, ROLL_DAYS)

  // Everything a "move it all" could actually move. A habit occurrence is not
  // in it — see the row below — so on a day whose only leftovers are habits the
  // button is correctly absent rather than present and inert.
  const movable = unfinished.filter((e) => e.kind !== 'habit')

  if (!unfinished.length) {
    return (
      <div className="plan-body">
        {/* Two exits, two sentences. "Done" is the one thing this step exists to
            be able to say, and it has to stay true: an owner who moved every row
            to tomorrow decided about their day, they did not finish it. */}
        <p className="empty">
          {decided > 0 ? tr('shut.allDecided') : tr('shut.allDone')}
        </p>
      </div>
    )
  }
  return (
    <div className="plan-body plan-scroll">
      {!fieldNotes && <p className="plan-hint">{tr('shut.followsHint')}</p>}
      {/* The whole-list version of the arm every row has, and worth its own
          control: "none of this happened today, all of it happens tomorrow" is
          the commonest true answer, and paying for it one row at a time is what
          makes a shutdown feel like paperwork. Offered from two rows up, because
          on one leftover the per-row button already says it. */}
      {movable.length > 1 && (
        <div className="shut-all">
          <button type="button" className="btn ghost"
            onClick={() => { for (const e of movable) onRoll(e, tomorrow) }}>
            {tr('shut.moveAll', { count: movable.length })}
          </button>
        </div>
      )}
      <ul className="today-list">
        {unfinished.map((e) => {
          // `titleOf` is empty before the tasks land, while the app asks the
          // server once more about a task it cannot find, and for as long as
          // the task's list fails to load; a blank row on the one screen whose
          // job is deciding about rows is worse than a placeholder.
          const name = titleOf(e) || tr('shut.thisTask')
          return (
            <li key={e.entry_id} className="today-row shut-row">
              <span className="today-title" dir={textDir(name)}>{name}</span>
              {/* The arms on their OWN line, always, rather than fitted beside
                  the title when they happen to fit. Measured in a browser: at
                  the dialog's width the last of the three wrapped anyway, and
                  wrapped to a different indent on every row — so a list whose
                  whole job is being scanned had a ragged left edge and no two
                  rows the same height. One shape, every row, every width. */}
              <span className="shut-arms">
                {/* A habit occurrence has no move arm, and cannot: tomorrow gets
                    its own from the rule, so moving one would either duplicate
                    it or fabricate an occurrence on a day the rule does not
                    schedule. Declining it is still a real answer — "I did not do
                    this today". */}
                {e.kind !== 'habit' && (
                  <>
                    <button type="button" className="btn ghost shut-act"
                      aria-label={tr('shut.moveToTomorrow', { task: name })}
                      onClick={() => onRoll(e, tomorrow)}>{tr('shut.tomorrow')}</button>
                    {/* The field with the most to gain: it shows no value at
                        all (picking a day IS the whole of it), so before the
                        picker opened on a tap there was nothing on screen to
                        aim at but the glyph. */}
                    <DateTimeInput plain type="date" className="input shut-date"
                      aria-label={tr('shut.moveToDay', { task: name })}
                      min={tomorrow} max={max} value=""
                      onChange={(ev) => { if (ev.target.value) onRoll(e, ev.target.value) }} />
                  </>
                )}
                <button type="button" className="btn ghost shut-act"
                  aria-label={tr('shut.takeOff', { task: name })}
                  onClick={() => onDrop(e)}>{tr('shut.offThePlan')}</button>
              </span>
            </li>
          )
        })}
      </ul>
    </div>
  )
}

/** Step three: a line about the day. */
function ReflectStep({ reflection, onReflect }: {
  reflection: string | null
  onReflect: (text: string) => void
}) {
  const tr = useT()
  const fieldNotes = useFieldNotes()
  const [draft, setDraft] = useState(reflection ?? '')

  // Committed on UNMOUNT as well as on blur, and the effect ADDS a path rather
  // than replacing one. Browsers fire no `blur`/`focusout` for a focused element
  // removed from the DOM (Chrome and Safari, so every iOS install), and Escape —
  // `useEscape(onClose)` on the window — unmounts this whole overlay. So the one
  // field in the app that holds free prose, under a hint promising "Kept with
  // the day", threw it away for the one closer that does not blur first. The ✕
  // and the scrim were always safe: their mousedown blurs the field.
  //
  // Read through refs so the cleanup can run once, on unmount, and still see the
  // LAST draft — a cleanup depending on `draft` would fire on every keystroke,
  // which is the write storm the blur handler exists to avoid.
  const latest = useRef(draft)
  latest.current = draft
  const saved = useRef(reflection ?? '')
  saved.current = reflection ?? ''
  const commit = useRef(onReflect)
  commit.current = onReflect
  useEffect(() => () => {
    if (latest.current !== saved.current) commit.current(latest.current)
  }, [])

  return (
    <div className="plan-body">
      <label className="plan-label" htmlFor="shut-reflect">
        {tr('shut.howDidItGo')}
      </label>
      <textarea id="shut-reflect" className="input shut-reflect" rows={4} autoFocus
        value={draft} placeholder={tr('shut.reflectPlaceholder')}
        aria-label={tr('shut.reflectAria')}
        onChange={(e) => setDraft(e.target.value)}
        // On blur rather than per keystroke: this is prose, and a PATCH per
        // character would be a write storm for a field nobody is racing on.
        // `saved` is updated by the render that follows, so the unmount effect
        // above does not send it a second time.
        onBlur={() => { if (draft !== (reflection ?? '')) onReflect(draft) }} />
      {!fieldNotes && <p className="plan-hint">{tr('shut.reflectHint')}</p>}
    </div>
  )
}

/** `day` plus `n` days, as a day key. Local-midnight parsing, like every other
 *  day-key arithmetic in this app: a bare "2026-08-24" parses as UTC and lands
 *  on the previous day for every viewer west of it. */
function addDayKey(day: string, n: number): string {
  const d = new Date(`${day}T00:00`)
  d.setDate(d.getDate() + n)
  const p = (x: number) => String(x).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

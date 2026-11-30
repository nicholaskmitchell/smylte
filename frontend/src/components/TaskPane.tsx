// A task's details in the right pane of the Tasks split (TasksView), the same
// form the modal holds in a frame of its own. Not a dialog: the list beside it
// stays in reach, so Save leaves it open, and only the actions that take the
// row off the list close it.
//
// It is still a layer (layers.ts), for what a layer gives that is not about
// covering the page: Back closes it and asks first when there is unsaved input,
// and focus moves into it when it opens.

import { useEffect, useRef, useState, type KeyboardEvent, type MutableRefObject } from 'react'
import { useT } from '../i18n'
import { useLayer } from '../layers'
import type { Task } from '../api'
import { IconInk } from './Marks'
import { TaskForm, type TaskDraft, type TaskFormProps } from './TaskModal'

const noop = () => {}

export function TaskPane({ task, onClose, draft, onDraft, rebase, onUnsaved, onLayer, lastFocused,
  busy, ...form }: Omit<TaskFormProps,
    'task' | 'onCreate' | 'onMultiple' | 'initialTitle' | 'idPrefix' | 'saveAware'
    | 'draft' | 'onDraft' | 'rebase' | 'onUnsaved' | 'busy'> & {
  task: Task
  draft: TaskDraft | undefined
  onDraft: (d: TaskDraft) => void
  rebase: number
  onUnsaved: (u: boolean) => void
  /** The pane's layer id, for an ask about it (`askDiscard`). */
  onLayer?: (id: number) => void
  /** The last element focused inside the pane, for "Keep editing" to return to. */
  lastFocused: MutableRefObject<HTMLElement | null>
  /** A Save from the pane is in flight: Back (layers.ts), ✕ and Escape wait for
   *  it, the fields are read-only, and Save, Park, Won't do and the late/moved
   *  answer ignore presses, until it is answered. */
  busy: boolean
}) {
  const tr = useT()
  const boxRef = useRef<HTMLElement>(null)
  const headId = 'task-pane-head'
  const [unsaved, setUnsaved] = useState(false)
  const layer = useLayer(onClose, { unsaved, busy, dialog: boxRef })
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { onLayer?.(layer) }, [layer])

  // Closing waits for a Save in flight, as Back does: a task closed and opened
  // again meanwhile would show the input the save may yet fail on as saved.
  const close = () => { if (!busy) onClose() }
  // Escape is the pane's own key, not the window's: the list beside it is in
  // reach, and an Escape there (the composer, an inline field) belongs to it.
  const onKeyDown = (e: KeyboardEvent<HTMLElement>) => {
    if (e.key === 'Escape' && !e.defaultPrevented) close()
  }

  return (
    <section className="task-pane-detail" ref={boxRef} tabIndex={-1} aria-labelledby={headId}
      onKeyDown={onKeyDown}
      onFocus={(e) => { lastFocused.current = e.target as HTMLElement }}>
      <div className="modal-head">
        <h2 className="modal-title" id={headId}>{tr('taskModal.edit')}</h2>
        <button className="icon-btn" onClick={close} aria-disabled={busy ? 'true' : undefined}
          aria-label={tr('common.close')}>✕<IconInk icon="close" /></button>
      </div>
      <TaskForm task={task} {...form} onClose={onClose} onCreate={noop} onMultiple={noop}
        idPrefix="task-pane" saveAware busy={busy} draft={draft} onDraft={onDraft} rebase={rebase}
        onUnsaved={(u) => { setUnsaved(u); onUnsaved(u) }} />
    </section>
  )
}

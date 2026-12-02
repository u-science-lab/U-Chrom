/**
 * Control channel & AG-UI state sync:
 * - receives actions and remote activity phases over `/api/control/events`
 * - runs actions with `actions.ts` and replies to `/api/control/results/{id}`
 * - pushes debounced canonical workspace state (`POST /api/control/state`) with
 *   a monotonic per-page `revision` so AG-UI subscribers receive live `STATE_DELTA`.
 */

import {
  EventType,
  type ActivityDeltaEvent,
  type ActivitySnapshotEvent,
  type BaseEvent,
  type CustomEvent,
  type RunFinishedEvent,
  type RunStartedEvent,
} from '@ag-ui/core'
import { applyPatch, type Operation } from 'fast-json-patch'
import { getWorkspaceSnapshot, runAction } from './actions'
import { useActivity } from './activity'
import { useStore } from './store'
import { fromAguiInterrupt, type ActiveInterrupt } from './triage'

const PAGE_ID = `p${Math.random().toString(36).slice(2, 10)}`
export const CONTROLPAGE_ID = PAGE_ID

async function reply(id: string, body: { ok: boolean; result?: unknown; error?: string }) {
  try {
    await fetch(`/api/control/results/${id}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
  } catch {
    /* the caller times out */
  }
}

function markActive() {
  fetch(`/api/control/active?page=${PAGE_ID}`, { method: 'POST' }).catch(() => undefined)
}

/** Connect once; the browser's EventSource reconnects by itself after a server restart. */
export function startControl(): () => void {
  if (typeof EventSource === 'undefined') return () => undefined
  const es = new EventSource(`/api/control/events?page=${PAGE_ID}`)
  let revision = 0
  let lastJson = ''
  let timer: ReturnType<typeof setTimeout> | null = null

  const syncState = async (force = false) => {
    if (timer) {
      clearTimeout(timer)
      timer = null
    }
    const snap = getWorkspaceSnapshot()
    if (!snap) return
    const nextJson = JSON.stringify(snap)
    if (!force && nextJson === lastJson) return
    lastJson = nextJson
    const rev = ++revision
    try {
      await fetch('/api/control/state', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ page: PAGE_ID, revision: rev, state: snap }),
      })
    } catch {
      /* ignore transient network errors during reload */
    }
  }

  const scheduleSync = () => {
    if (timer) clearTimeout(timer)
    timer = setTimeout(() => {
      void syncState(false)
    }, 40)
  }

  const unsub = useStore.subscribe(() => {
    scheduleSync()
  })

  es.addEventListener('action', (ev) => {
    const msg = JSON.parse((ev as MessageEvent).data) as { id: string; name: string; args: Record<string, unknown> }
    runAction(msg.name, msg.args)
      .then(async (result) => {
        await syncState(false)
        await reply(msg.id, { ok: true, result: result ?? null })
      })
      .catch((e: unknown) => reply(msg.id, { ok: false, error: e instanceof Error ? e.message : String(e) }))
  })

  const activityStates = new Map<string, Record<string, unknown>>()

  es.addEventListener('agui', (ev) => {
    try {
      const event = JSON.parse((ev as MessageEvent).data) as BaseEvent
      const s = useStore.getState()
      if (event.type === EventType.RUN_FINISHED) {
        const rf = event as RunFinishedEvent
        if (rf.outcome && typeof rf.outcome === 'object' && rf.outcome.type === 'interrupt' && rf.outcome.interrupts?.length) {
          const parsed = fromAguiInterrupt(rf.outcome.interrupts[0])
          if (parsed) s.setActiveInterrupt(parsed)
        }
      } else if (event.type === EventType.RUN_STARTED) {
        const rs = event as RunStartedEvent
        const resumedId = (rs.metadata as Record<string, unknown> | undefined)?.resumedFromInterrupt
        if (typeof resumedId === 'string' && (!s.activeInterrupt || s.activeInterrupt.id === resumedId)) {
          s.setActiveInterrupt(null)
        }
      } else if (event.type === EventType.CUSTOM) {
        const ce = event as CustomEvent
        if (ce.name === 'uchrom.interrupt.resolved') {
          const rid = (ce.value as { id?: string } | undefined)?.id
          if (!s.activeInterrupt || s.activeInterrupt.id === rid) s.setActiveInterrupt(null)
        }
      } else if (event.type === EventType.ACTIVITY_SNAPSHOT) {
        const asnap = event as ActivitySnapshotEvent
        const content = { ...(asnap.content ?? {}) }
        activityStates.set(asnap.messageId, content)
        const phaseId = `remote:${asnap.messageId}`
        const act = useActivity.getState()
        if (content.status === 'running') act.startPhase(phaseId, String(content.text ?? ''), typeof content.hint === 'string' ? content.hint : undefined)
        else act.endPhase(phaseId)
      } else if (event.type === EventType.ACTIVITY_DELTA) {
        const adelta = event as ActivityDeltaEvent
        const prev = activityStates.get(adelta.messageId) ?? {}
        const patched = applyPatch(prev, (adelta.patch ?? []) as unknown as Operation[], false, false).newDocument
        activityStates.set(adelta.messageId, patched)
        const phaseId = `remote:${adelta.messageId}`
        const act = useActivity.getState()
        if (patched.status === 'running') act.startPhase(phaseId, String(patched.text ?? ''), typeof patched.hint === 'string' ? patched.hint : undefined)
        else {
          act.endPhase(phaseId)
          activityStates.delete(adelta.messageId)
        }
      }
    } catch {
      /* ignore malformed AG-UI frame */
    }
  })

  es.addEventListener('interrupt', (ev) => {
    try {
      const msg = JSON.parse((ev as MessageEvent).data) as
        | { action: 'open'; interrupt: ActiveInterrupt }
        | { action: 'close'; id: string; status: string; reason?: string | null }
      const s = useStore.getState()
      if (msg.action === 'open' && msg.interrupt) {
        s.setActiveInterrupt(msg.interrupt)
      } else if (msg.action === 'close') {
        s.clearActiveInterrupt(msg.id)
      }
    } catch {
      /* malformed interrupt frame */
    }
  })

  // the page the researcher last used receives actions when several are open
  window.addEventListener('focus', markActive)
  es.addEventListener('hello', (ev) => {
    try {
      const hello = JSON.parse((ev as MessageEvent).data) as { page: string; pending_interrupt?: ActiveInterrupt | null }
      if ('pending_interrupt' in hello) {
        useStore.getState().setActiveInterrupt(hello.pending_interrupt ?? null)
      }
    } catch {
      /* ignore malformed hello */
    }
    markActive()
    void syncState(true)
  })

  return () => {
    if (timer) clearTimeout(timer)
    unsub()
    es.close()
    window.removeEventListener('focus', markActive)
  }
}

import { useEffect, useMemo, useState } from 'react'
import { runAction } from '../actions'
import { datasetChroms } from '../genome'
import { CONTROLPAGE_ID } from '../control'
import { fieldKey, useStore } from '../store'
import {
  evaluateQcPreview,
  initialQcValues,
  nextUndecidedIndex,
  summarizeTriageDraft,
  toAguiResumeEntry,
  triageTargetLocus,
  type ActiveInterrupt,
  type QcControl,
  type TriageDecision,
  type TriageEntryDraft,
} from '../triage'
import { loadFieldValues } from '../useOmicsLoader'

async function postResolve(interruptId: string, status: 'resolved' | 'cancelled', payload: Record<string, unknown>): Promise<void> {
  const resumeEntry = toAguiResumeEntry(interruptId, CONTROLPAGE_ID, status, payload)
  const r = await fetch(`/api/agui/interrupts/${encodeURIComponent(interruptId)}/resolve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ page: CONTROLPAGE_ID, ...resumeEntry, ...payload }),
  })
  if (!r.ok) {
    const err = await r.json().catch(() => ({}))
    throw new Error((err as { detail?: string }).detail || `HTTP ${r.status}`)
  }
}

export function TriageDock() {
  const intr = useStore((s) => s.activeInterrupt)
  const clearActiveInterrupt = useStore((s) => s.clearActiveInterrupt)
  const cursor = useStore((s) => s.triageIndex)
  const setCursor = useStore((s) => s.setTriageIndex)
  const activeDsId = useStore((s) => s.activeDatasetId)
  const datasets = useStore((s) => s.datasets)
  const setActiveDataset = useStore((s) => s.setActiveDataset)

  const [collapsed, setCollapsed] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [errMsg, setErrMsg] = useState<string | null>(null)
  const [draft, setDraft] = useState<Record<string, TriageEntryDraft>>({})
  const [qcValues, setQcValues] = useState<Record<string, number | string | boolean>>({})
  const [summaryNote, setSummaryNote] = useState('')

  // Reset local draft state when a new interrupt opens
  useEffect(() => {
    setCollapsed(false)
    setSubmitting(false)
    setErrMsg(null)
    setSummaryNote('')
    if (!intr) {
      setDraft({})
      setQcValues({})
      return
    }
    if (intr.kind === 'triage') {
      const init: Record<string, TriageEntryDraft> = {}
      for (const it of intr.items) init[it.id] = { decision: null, note: it.note ?? '' }
      setDraft(init)
      setCursor(0)
    } else {
      setQcValues(initialQcValues(intr.controls))
    }
  }, [intr?.id]) // eslint-disable-line react-hooks/exhaustive-deps

  const boundDatasetMismatch = !!(intr?.dataset_id && activeDsId && intr.dataset_id !== activeDsId)
  const boundDs = intr?.dataset_id ? datasets.find((d) => d.id === intr.dataset_id) : datasets.find((d) => d.id === activeDsId)

  // Navigate workspace when active triage item changes (only when on the bound dataset)
  useEffect(() => {
    if (!intr || intr.kind !== 'triage' || !intr.auto_navigate || boundDatasetMismatch) return
    const item = intr.items[cursor]
    if (!item || !boundDs) return
    const loc = triageTargetLocus(item, datasetChroms(boundDs))
    if (loc) useStore.getState().setLocus(loc)
    if (item.cells?.length) {
      void runAction('select_cells', { cells: item.cells, dataset_id: boundDs.id }).catch(() => undefined)
    } else if (item.cell_id) {
      if (useStore.getState().activeDatasetId === boundDs.id) {
        useStore.getState().focusCell(item.cell_id)
      }
    }
  }, [intr?.id, cursor, boundDatasetMismatch]) // eslint-disable-line react-hooks/exhaustive-deps

  const qcTargetDsId = intr?.kind === 'qc_gate' ? (intr.dataset_id ?? activeDsId) : null
  const qcTargetRevision = useStore((s) =>
    qcTargetDsId ? s.datasets.find((d) => d.id === qcTargetDsId)?.overlay_revision : undefined,
  )
  const qcKnownFieldsKey = useStore((s) => {
    if (!qcTargetDsId || !intr || intr.kind !== 'qc_gate') return ''
    const ds = s.datasets.find((d) => d.id === qcTargetDsId)
    if (!ds) return ''
    return intr.controls
      .filter((c) => c.preview_field && (ds.cell_fields === undefined || ds.cell_fields.some((f) => f.name === c.preview_field)))
      .map((c) => c.preview_field)
      .join('\u0000')
  })

  const qcMissingFieldsKey = useStore((s) => {
    if (!qcTargetDsId || !qcKnownFieldsKey) return ''
    return qcKnownFieldsKey
      .split('\u0000')
      .filter((field) => !s.cellValues[fieldKey(qcTargetDsId, field)])
      .join('\u0000')
  })

  // Load any cell_fields needed by QC Gate live preview
  useEffect(() => {
    if (!intr || intr.kind !== 'qc_gate' || boundDatasetMismatch || !qcTargetDsId) return
    for (const field of qcKnownFieldsKey ? qcKnownFieldsKey.split('\u0000') : []) {
      loadFieldValues(qcTargetDsId, field)
    }
  }, [intr?.id, qcTargetDsId, qcTargetRevision, qcKnownFieldsKey, qcMissingFieldsKey, boundDatasetMismatch]) // eslint-disable-line react-hooks/exhaustive-deps

  // Keyboard shortcuts for fast triage (y/1 = accept, n/2 = reject, u/3 = unsure, [/Left & ]/Right)
  useEffect(() => {
    if (!intr || intr.kind !== 'triage' || collapsed || boundDatasetMismatch) return
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return
      const tag = (e.target as HTMLElement | null)?.tagName?.toLowerCase()
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || (e.target as HTMLElement | null)?.isContentEditable) return
      const item = intr.items[cursor]
      if (!item) return
      const decide = (dec: TriageDecision) => {
        e.preventDefault()
        setDraft((prev) => {
          const next = { ...prev, [item.id]: { decision: dec, note: prev[item.id]?.note ?? '' } }
          setCursor(nextUndecidedIndex(intr.items, next, cursor))
          return next
        })
      }
      if (e.key === 'y' || e.key === 'Y' || e.key === '1') decide('accept')
      else if (e.key === 'n' || e.key === 'N' || e.key === '2') decide('reject')
      else if (e.key === 'u' || e.key === 'U' || e.key === '3') decide('unsure')
      else if (e.key === '[' || e.key === 'ArrowLeft') {
        e.preventDefault()
        setCursor((cursor - 1 + intr.items.length) % intr.items.length)
      } else if (e.key === ']' || e.key === 'ArrowRight') {
        e.preventDefault()
        setCursor((cursor + 1) % intr.items.length)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [intr, cursor, collapsed, boundDatasetMismatch, setCursor])

  const cellList = useStore((s) => {
    const id = intr?.dataset_id ?? s.activeDatasetId
    return id ? s.cells[id] : undefined
  })
  const cellValues = useStore((s) => s.cellValues)

  const qcPreview = useMemo(() => {
    if (!intr || intr.kind !== 'qc_gate') return null
    const dsId = intr.dataset_id ?? activeDsId
    if (!dsId) return null
    const ids = (cellList ?? []).map((c) => c.cell_id)
    return evaluateQcPreview(intr.controls, qcValues, ids, (f) => cellValues[fieldKey(dsId, f)])
  }, [intr, qcValues, cellList, cellValues, activeDsId])

  if (!intr) return null

  const handleCancel = async () => {
    const targetId = intr.id
    setSubmitting(true)
    setErrMsg(null)
    try {
      await postResolve(targetId, 'cancelled', { note: summaryNote || undefined })
      clearActiveInterrupt(targetId)
    } catch (e) {
      setErrMsg(e instanceof Error ? e.message : String(e))
      setSubmitting(false)
    }
  }

  const handleSubmitTriage = async () => {
    const targetId = intr.id
    setSubmitting(true)
    setErrMsg(null)
    try {
      const { decisions } = summarizeTriageDraft(intr.items, draft)
      await postResolve(targetId, 'resolved', { decisions, note: summaryNote || undefined })
      clearActiveInterrupt(targetId)
    } catch (e) {
      setErrMsg(e instanceof Error ? e.message : String(e))
      setSubmitting(false)
    }
  }

  const handleSubmitQc = async () => {
    const targetId = intr.id
    setSubmitting(true)
    setErrMsg(null)
    try {
      await postResolve(targetId, 'resolved', { values: qcValues, note: summaryNote || undefined })
      clearActiveInterrupt(targetId)
    } catch (e) {
      setErrMsg(e instanceof Error ? e.message : String(e))
      setSubmitting(false)
    }
  }

  if (collapsed) {
    return (
      <div className="triage-dock collapsed" data-capture="skip" role="region" aria-label="Agent review paused">
        <span className="triage-pill">⏸ {intr.kind === 'triage' ? 'Triage' : 'QC Gate'}</span>
        <span className="triage-title-inline">{intr.title}</span>
        <button className="btn-xs" onClick={() => setCollapsed(false)}>
          Expand
        </button>
      </div>
    )
  }

  return (
    <div className="triage-dock" data-capture="skip" role="region" aria-label={intr.title}>
      <div className="triage-head">
        <div className="triage-head-left">
          <span className="triage-pill">{intr.kind === 'triage' ? 'Visual Triage' : 'QC Gate'}</span>
          <strong>{intr.title}</strong>
        </div>
        <div className="triage-head-actions">
          <button className="btn-xs" onClick={() => setCollapsed(true)} title="Minimize so full canvas is visible">
            —
          </button>
          <button className="btn-xs" disabled={submitting} onClick={handleCancel} title="Cancel and abort pause">
            Cancel
          </button>
        </div>
      </div>

      {intr.prompt && <div className="triage-prompt muted small">{intr.prompt}</div>}

      {boundDatasetMismatch && (
        <div className="triage-mismatch">
          <span>Paused on dataset <b>{boundDs?.name ?? intr.dataset_id}</b>.</span>
          {intr.dataset_id && (
            <button className="btn-xs" onClick={() => setActiveDataset(intr.dataset_id)}>
              Switch back
            </button>
          )}
        </div>
      )}

      {intr.kind === 'triage' ? (
        <TriageQueueBody
          intr={intr}
          cursor={cursor}
          setCursor={setCursor}
          draft={draft}
          setDraft={setDraft}
          summaryNote={summaryNote}
          setSummaryNote={setSummaryNote}
          disabled={submitting || boundDatasetMismatch}
          onSubmit={handleSubmitTriage}
        />
      ) : (
        <QcGateBody
          intrId={intr.id}
          datasetId={intr.dataset_id ?? activeDsId}
          controls={intr.controls}
          values={qcValues}
          setValues={setQcValues}
          preview={qcPreview}
          summaryNote={summaryNote}
          setSummaryNote={setSummaryNote}
          disabled={submitting || boundDatasetMismatch}
          onSubmit={handleSubmitQc}
        />
      )}

      {errMsg && <div className="error small triage-err">{errMsg}</div>}
    </div>
  )
}

function TriageQueueBody({
  intr,
  cursor,
  setCursor,
  draft,
  setDraft,
  summaryNote,
  setSummaryNote,
  disabled,
  onSubmit,
}: {
  intr: ActiveInterrupt
  cursor: number
  setCursor: (idx: number) => void
  draft: Record<string, TriageEntryDraft>
  setDraft: React.Dispatch<React.SetStateAction<Record<string, TriageEntryDraft>>>
  summaryNote: string
  setSummaryNote: (v: string) => void
  disabled: boolean
  onSubmit: () => void
}) {
  const item = intr.items[cursor]
  const curEntry = item ? draft[item.id] : undefined
  const stats = useMemo(() => summarizeTriageDraft(intr.items, draft), [intr.items, draft])

  const setDecision = (dec: TriageDecision) => {
    if (!item) return
    setDraft((prev) => {
      const next = { ...prev, [item.id]: { decision: dec, note: prev[item.id]?.note ?? '' } }
      setCursor(nextUndecidedIndex(intr.items, next, cursor))
      return next
    })
  }

  const acceptRemaining = () => {
    setDraft((prev) => {
      const next = { ...prev }
      for (const it of intr.items) {
        if (!next[it.id]?.decision) next[it.id] = { decision: 'accept', note: next[it.id]?.note ?? '' }
      }
      return next
    })
  }

  if (!item) return null
  return (
    <div className="triage-body">
      <div className="triage-nav-row">
        <button className="btn-xs" disabled={disabled} onClick={() => setCursor((cursor - 1 + intr.items.length) % intr.items.length)} title="Previous candidate ([ or ←)">
          ‹ Prev
        </button>
        <span className="triage-item-title">
          <b>
            {cursor + 1} / {intr.items.length}
          </b>{' '}
          · {item.label}
          {item.score !== undefined && <span className="muted"> · score {Number(item.score).toPrecision(3)}</span>}
        </span>
        <button className="btn-xs" disabled={disabled} onClick={() => setCursor((cursor + 1) % intr.items.length)} title="Next candidate (] or →)">
          Next ›
        </button>
      </div>

      {item.metrics && Object.keys(item.metrics).length > 0 && (
        <div className="triage-metrics muted small">
          {Object.entries(item.metrics).map(([k, v]) => (
            <span key={k} className="triage-metric-chip">
              {k}: {typeof v === 'number' ? Number(v.toPrecision(4)) : v}
            </span>
          ))}
        </div>
      )}

      <div className="triage-decision-row">
        <button
          className={`triage-btn accept${curEntry?.decision === 'accept' ? ' active' : ''}`}
          disabled={disabled}
          onClick={() => setDecision('accept')}
          title="Shortcut: Y or 1"
        >
          ✓ Accept (Y)
        </button>
        <button
          className={`triage-btn reject${curEntry?.decision === 'reject' ? ' active' : ''}`}
          disabled={disabled}
          onClick={() => setDecision('reject')}
          title="Shortcut: N or 2"
        >
          ✕ Reject (N)
        </button>
        <button
          className={`triage-btn unsure${curEntry?.decision === 'unsure' ? ' active' : ''}`}
          disabled={disabled}
          onClick={() => setDecision('unsure')}
          title="Shortcut: U or 3"
        >
          ? Unsure (U)
        </button>
        <input
          className="triage-note-input"
          placeholder="Item note (optional)…"
          value={curEntry?.note ?? ''}
          disabled={disabled}
          onChange={(e) =>
            setDraft((prev) => ({
              ...prev,
              [item.id]: { decision: prev[item.id]?.decision ?? null, note: e.target.value },
            }))
          }
        />
      </div>

      <div className="triage-footer">
        <span className="muted small">
          ✓ {stats.accepted} · ✕ {stats.rejected} · ? {stats.unsure}
          {stats.undecided > 0 ? ` · ${stats.undecided} undecided` : ''}
        </span>
        <div className="triage-footer-actions">
          {stats.undecided > 0 && (
            <button className="btn-xs" disabled={disabled} onClick={acceptRemaining}>
              Accept remaining ({stats.undecided})
            </button>
          )}
          <input
            className="triage-summary-input"
            placeholder="Overall note…"
            value={summaryNote}
            disabled={disabled}
            onChange={(e) => setSummaryNote(e.target.value)}
          />
          <button className="triage-submit" disabled={disabled} onClick={onSubmit}>
            Submit Review
          </button>
        </div>
      </div>
    </div>
  )
}

function QcGateBody({
  intrId,
  datasetId,
  controls,
  values,
  setValues,
  preview,
  summaryNote,
  setSummaryNote,
  disabled,
  onSubmit,
}: {
  intrId: string
  datasetId: string | null
  controls: QcControl[]
  values: Record<string, number | string | boolean>
  setValues: React.Dispatch<React.SetStateAction<Record<string, number | string | boolean>>>
  preview: ReturnType<typeof evaluateQcPreview> | null
  summaryNote: string
  setSummaryNote: (v: string) => void
  disabled: boolean
  onSubmit: () => void
}) {
  const applyPreviewSelection = () => {
    if (!preview?.matchedCells.length || !datasetId) return
    if (useStore.getState().activeInterrupt?.id !== intrId) return
    void runAction('select_cells', { cells: preview.matchedCells, dataset_id: datasetId }).catch(() => undefined)
  }

  return (
    <div className="triage-body qc-body">
      <div className="qc-controls-list">
        {controls.map((c) => {
          const val = values[c.key]
          return (
            <div key={c.key} className="qc-control-row">
              <label className="qc-label">
                {c.label}
                {c.unit ? <span className="muted"> ({c.unit})</span> : null}
              </label>
              {c.kind === 'slider' && (
                <div className="qc-slider-wrap">
                  <input
                    type="range"
                    min={c.min ?? 0}
                    max={c.max ?? 1}
                    step={c.step ?? ((c.max ?? 1) - (c.min ?? 0)) / 100}
                    value={Number(val ?? c.default ?? 0)}
                    disabled={disabled}
                    onChange={(e) => setValues((p) => ({ ...p, [c.key]: Number(e.target.value) }))}
                  />
                  <span className="qc-val">{Number(val ?? 0).toPrecision(4)}</span>
                </div>
              )}
              {c.kind === 'number' && (
                <input
                  type="number"
                  className="num"
                  min={c.min}
                  max={c.max}
                  step={c.step ?? 'any'}
                  value={Number(val ?? c.default ?? 0)}
                  disabled={disabled}
                  onChange={(e) => setValues((p) => ({ ...p, [c.key]: Number(e.target.value) }))}
                />
              )}
              {c.kind === 'select' && (
                <select
                  value={String(val ?? c.default ?? '')}
                  disabled={disabled}
                  onChange={(e) => setValues((p) => ({ ...p, [c.key]: e.target.value }))}
                >
                  {(c.options ?? []).map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              )}
              {c.kind === 'boolean' && (
                <input
                  type="checkbox"
                  checked={Boolean(val)}
                  disabled={disabled}
                  onChange={(e) => setValues((p) => ({ ...p, [c.key]: e.target.checked }))}
                />
              )}
            </div>
          )
        })}
      </div>

      <div className="triage-footer">
        <span className="muted small">
          {preview?.active ? (
            preview.missingFields.length ? (
              `Loading ${preview.missingFields.join(', ')}…`
            ) : (
              <>
                Live preview: <b>{preview.matchedCells.length}</b> / {preview.totalCells} cells match{' '}
                {preview.matchedCells.length > 0 && (
                  <button className="link" disabled={disabled} onClick={applyPreviewSelection}>
                    highlight in views
                  </button>
                )}
              </>
            )
          ) : (
            'Adjust parameters while inspecting views freely'
          )}
        </span>
        <div className="triage-footer-actions">
          <input
            className="triage-summary-input"
            placeholder="Note (optional)…"
            value={summaryNote}
            disabled={disabled}
            onChange={(e) => setSummaryNote(e.target.value)}
          />
          <button className="triage-submit" disabled={disabled} onClick={onSubmit}>
            Approve & Continue
          </button>
        </div>
      </div>
    </div>
  )
}

import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { fmtBp } from '../filters'
import { useStore } from '../store'
import { isPointPick } from '../types'
import { fmtNum } from './format'

/** Details of the clicked trace / point, shown in the pane where it was clicked. */
export function PickLabel({ paneId }: { paneId?: string }) {
  const pick = useStore((s) => s.pick)
  const dsId = useStore((s) => s.activeDatasetId)
  const addAnnotation = useStore((s) => s.addAnnotation)
  const layer = useStore((s) => s.layers.find((l) => !isPointPick(s.pick) && l.id === s.pick?.layerId))
  const manyCells = useStore((s) => ((s.activeDatasetId && s.cells[s.activeDatasetId]) || []).length > 1)
  const openCellView = useStore((s) => s.openCellView)
  const openTraceView = useStore((s) => s.openTraceView)
  const pane = useStore((s) => s.workspace.panes.find((p) => p.id === (paneId ?? s.workspace.activePane)))
  const setPick = useStore((s) => s.setPick)
  const [pinOpen, setPinOpen] = useState(false)
  const [pinLabel, setPinLabel] = useState('')
  const [pinNote, setPinNote] = useState('')
  useEffect(() => {
    setPinOpen(false)
    setPinNote('')
    if (!pick) {
      setPinLabel('')
      return
    }
    if (isPointPick(pick)) setPinLabel(`${pick.set.toUpperCase()} ${pick.label}`)
    else setPinLabel(`${pick.segment.chrom}:${fmtBp(pick.binStart)}`)
  }, [pick])
  // keep the label inside the pane (flip left / up near the edges)
  const ref = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null)
  useLayoutEffect(() => {
    const el = ref.current
    const box = el?.parentElement
    if (!el || !box || !pick) return setPos(null)
    const { x, y } = pick.screen
    const w = el.offsetWidth
    const h = el.offsetHeight
    const left = x + 14 + w > box.clientWidth ? Math.max(0, x - 14 - w) : x + 14
    const top = y + 14 + h > box.clientHeight ? Math.max(0, y - 14 - h) : y + 14
    setPos({ left, top })
  }, [pick, pinOpen])
  if (!pick || (paneId && pick.paneId && pick.paneId !== paneId)) return null
  const cell = isPointPick(pick) ? pick.cellId : pick.segment.cell_id
  const savePin = () => {
    if (!dsId) return
    if (isPointPick(pick)) {
      addAnnotation(dsId, {
        author: 'user',
        kind: 'point_3d',
        label: pinLabel.trim() || `${pick.set.toUpperCase()} ${pick.label}`,
        note: pinNote.trim() || null,
        cell_id: pick.cellId,
        space: `points:${pick.set}:${pick.label}`,
        position: pick.position,
      })
    } else {
      const seg = pick.segment
      const step = Math.max(1, Math.round((seg.end - seg.start) / Math.max(1, seg.n_points)))
      addAnnotation(dsId, {
        author: 'user',
        kind: 'locus',
        label: pinLabel.trim() || `${seg.chrom}:${fmtBp(pick.binStart)}`,
        note: pinNote.trim() || null,
        chrom: seg.chrom,
        start: pick.binStart,
        end: pick.binStart + step,
        cell_id: seg.cell_id,
      })
    }
    setPinOpen(false)
    setPick(null)
  }
  const pinControl = (
    <div className="pick-pin-box" data-capture="skip">
      {!pinOpen ? (
        <button className="pick-open pick-pin-btn" onClick={() => setPinOpen(true)} title="Pin this locus / 3-D point as a visual annotation">
          📌 Pin annotation
        </button>
      ) : (
        <div className="pick-pin-form">
          <input
            value={pinLabel}
            placeholder="Annotation label…"
            autoFocus
            onChange={(e) => setPinLabel(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') savePin()
              else if (e.key === 'Escape') setPinOpen(false)
            }}
          />
          <input
            value={pinNote}
            placeholder="Note for AI (optional)…"
            onChange={(e) => setPinNote(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') savePin()
              else if (e.key === 'Escape') setPinOpen(false)
            }}
          />
          <div className="pick-pin-actions">
            <button className="btn-xs" onClick={savePin}>
              Save Pin
            </button>
            <button className="btn-xs" onClick={() => setPinOpen(false)}>
              Cancel
            </button>
          </div>
        </div>
      )}
    </div>
  )
  const open =
    manyCells && cell !== null ? (
      <button
        className="pick-open"
        onClick={() => {
          openCellView(cell)
          setPick(null)
        }}
        title="Open this cell in a new view pinned to it"
      >
        ↗ Open cell in new view
      </button>
    ) : null
  if (isPointPick(pick)) {
    return (
      <div ref={ref} className="pick-label" style={pos ?? { left: pick.screen.x + 14, top: pick.screen.y + 14 }}>
        <div className="pick-title">
          {pick.set.toUpperCase()} {pick.label}
        </div>
        {pick.cellId !== null && <div>cell {pick.cellId}</div>}
        {Object.entries(pick.values).map(([k, v]) => (
          <div key={k}>
            {k} {v === null ? '—' : fmtNum(v)}
          </div>
        ))}
        <div className="muted">
          xyz {pick.position.map((v) => v.toFixed(2)).join(', ')}
        </div>
        {open}
        {pinControl}
      </div>
    )
  }
  const seg = pick.segment
  // a view pinned to this cell (a single-cell view): the next step is one of its traces; the
  // global view (following the focus) opens the cell
  const pinnedHere = pane?.scope?.kind === 'cell' && pane.scope.cell === seg.cell_id
  const openTrace =
    !pinnedHere || pane?.trace ? null : (
      <button
        className="pick-open"
        onClick={() => {
          openTraceView(seg.cell_id, seg.trace_id)
          setPick(null)
        }}
        title="Open this trace in a new 3-D view"
      >
        ↗ Open trace in new view
      </button>
    )
  return (
    <div ref={ref} className="pick-label" style={pos ?? { left: pick.screen.x + 14, top: pick.screen.y + 14 }}>
      <div className="pick-title">trace {seg.trace_id}</div>
      {seg.cell_id !== null && <div>cell {seg.cell_id}</div>}
      <div>
        bin {seg.chrom}:{pick.binStart.toLocaleString('en-US')}
      </div>
      <div>
        segment {seg.chrom}:{fmtBp(seg.start)}-{fmtBp(seg.end)} · {seg.n_points} spots
      </div>
      {layer && <div className="muted">layer {layer.name}</div>}
      {pinnedHere ? openTrace : open}
      {pinControl}
    </div>
  )
}

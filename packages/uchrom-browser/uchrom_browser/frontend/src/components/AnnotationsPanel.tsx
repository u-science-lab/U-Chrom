import { useState } from 'react'
import { runAction } from '../actions'
import type { VisualAnnotation } from '../annotations'
import { fmtBp } from '../filters'
import { EMPTY_ANNOTATIONS, useStore } from '../store'

function describeAnchor(ann: VisualAnnotation): string {
  const parts: string[] = []
  if (ann.chrom && ann.start !== null && ann.start !== undefined) {
    const span1 = `${ann.chrom}:${fmtBp(ann.start)}-${fmtBp(ann.end ?? ann.start + 1)}`
    if (ann.start2 !== null && ann.start2 !== undefined) {
      const ch2 = ann.chrom2 ?? ann.chrom
      const span2 = `${ch2}:${fmtBp(ann.start2)}-${fmtBp(ann.end2 ?? ann.start2 + 1)}`
      parts.push(`${span1} × ${span2}`)
    } else {
      parts.push(span1)
    }
  }
  if (ann.cell_id) parts.push(`cell ${ann.cell_id}`)
  else if (ann.cells?.length) parts.push(`${ann.cells.length} cells`)
  if (ann.kind === 'spatial_box' && ann.x !== null && ann.x !== undefined && ann.y !== null && ann.y !== undefined) {
    parts.push(`${ann.space ?? 'scatter'} box`)
  }
  if (ann.position) {
    parts.push(`xyz (${ann.position.map((v) => v.toFixed(1)).join(', ')})`)
  }
  return parts.join(' · ') || ann.kind
}

export function AnnotationsPanel() {
  const dsId = useStore((s) => s.activeDatasetId)
  const list = useStore((s) => (s.activeDatasetId && s.annotations[s.activeDatasetId]) || EMPTY_ANNOTATIONS)
  const removeAnnotation = useStore((s) => s.removeAnnotation)
  const updateAnnotationNote = useStore((s) => s.updateAnnotationNote)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [noteDraft, setNoteDraft] = useState('')

  if (!dsId) return null

  const startEdit = (ann: VisualAnnotation) => {
    setEditingId(ann.id)
    setNoteDraft(ann.note ?? '')
  }

  const commitEdit = (id: string) => {
    updateAnnotationNote(dsId, id, noteDraft)
    setEditingId(null)
  }

  return (
    <div className="panel annotations-panel">
      <div className="panel-head annotations-head">
        <span>
          Visual Pins <span className="muted">({list.length})</span>
        </span>
        {list.length > 0 && (
          <button className="btn-xs" onClick={() => removeAnnotation(dsId, null, true)} title="Clear all annotations on this dataset">
            Clear all
          </button>
        )}
      </div>
      {list.length === 0 ? (
        <p className="muted small annotations-empty">
          No visual pins yet. Click <b>📌 Pin</b> in Matrix, Spatial/Embedding, or a picked 3-D locus — or call <code>ws.annotate(...)</code> from Python — to point and discuss regions across views.
        </p>
      ) : (
        <ul className="annotations-list">
          {list.map((ann) => (
            <li key={ann.id} className="annotation-item" data-annotation-id={ann.id}>
              <div className="annotation-main">
                <button
                  className="annotation-jump"
                  onClick={() => void runAction('focus_annotation', { id: ann.id }).catch(() => undefined)}
                  title="Jump views to this annotation"
                >
                  <span className="swatch round" style={{ background: ann.color }} />
                  <span className={`annotation-author ${ann.author}`}>{ann.author === 'user' ? 'YOU' : 'AI'}</span>
                  <span className="annotation-label">{ann.label}</span>
                </button>
                <button
                  className="icon-btn small"
                  onClick={() => startEdit(ann)}
                  title="Edit note"
                  aria-label={`Edit note for ${ann.label}`}
                >
                  ✎
                </button>
                <button
                  className="icon-btn small"
                  onClick={() => removeAnnotation(dsId, ann.id)}
                  title="Remove pin"
                  aria-label={`Remove ${ann.label}`}
                >
                  ×
                </button>
              </div>
              <div className="annotation-coords muted small">{describeAnchor(ann)}</div>
              {editingId === ann.id ? (
                <div className="annotation-note-edit">
                  <input
                    value={noteDraft}
                    placeholder="Add note for AI / collaborators…"
                    autoFocus
                    onChange={(e) => setNoteDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') commitEdit(ann.id)
                      else if (e.key === 'Escape') setEditingId(null)
                    }}
                  />
                  <button className="btn-xs" onClick={() => commitEdit(ann.id)}>
                    Save
                  </button>
                </div>
              ) : (
                ann.note && (
                  <div className="annotation-note small" onClick={() => startEdit(ann)} title="Click to edit note">
                    {ann.note}
                  </div>
                )
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

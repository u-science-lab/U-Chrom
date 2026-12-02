/**
 * Pure models and state helpers for Stage 2 HITL Visual Triage Queue and
 * Interactive QC Gate (`TriageDock.tsx`).
 */

import type { Interrupt as AguiInterrupt, ResumeEntry } from '@ag-ui/core'
import { clampLocus, GENOME, type ChromExtent, type Locus } from './genome'
import { TRIAGE_PREVIEW_COLOR, type VisualAnnotation } from './annotations'
import type { CellValue } from './types'

export type TriageDecision = 'accept' | 'reject' | 'unsure'

export interface TriageItem {
  id: string
  label: string
  kind?: string
  chrom?: string
  start?: number
  end?: number
  chrom2?: string
  start2?: number
  end2?: number
  cell_id?: string
  cells?: string[]
  score?: number
  metrics?: Record<string, number | string>
  note?: string
}

export interface QcControlOption {
  value: string
  label: string
}

export interface QcControl {
  key: string
  label: string
  kind: 'slider' | 'number' | 'select' | 'boolean'
  min?: number
  max?: number
  step?: number
  default: number | string | boolean
  unit?: string
  options?: QcControlOption[]
  preview_field?: string
  preview_op?: '>=' | '<=' | '=='
}

export interface ActiveInterrupt {
  id: string
  page: string
  dataset_id: string | null
  kind: 'triage' | 'qc_gate'
  title: string
  prompt?: string | null
  items: TriageItem[]
  controls: QcControl[]
  auto_navigate: boolean
  status: 'pending' | 'resolved' | 'cancelled'
}

export interface TriageEntryDraft {
  decision: TriageDecision | null
  note: string
}

/** Extract U-Chrom's `ActiveInterrupt` view model from an official `@ag-ui/core` `Interrupt` object. */
export function fromAguiInterrupt(intr: AguiInterrupt): ActiveInterrupt | null {
  const meta = (intr.metadata ?? {}) as Record<string, unknown>
  const nested = meta.interrupt as Partial<ActiveInterrupt> | undefined
  if (nested && typeof nested === 'object' && nested.id && (nested.kind === 'triage' || nested.kind === 'qc_gate')) {
    return nested as ActiveInterrupt
  }
  const kind = intr.reason === 'qc_gate' ? 'qc_gate' : intr.reason === 'triage' ? 'triage' : null
  if (!kind) return null
  return {
    id: intr.id,
    page: typeof meta.page === 'string' ? meta.page : '',
    dataset_id: typeof meta.dataset_id === 'string' ? meta.dataset_id : null,
    kind,
    title: typeof meta.title === 'string' ? meta.title : intr.message || intr.id,
    prompt: intr.message ?? null,
    items: Array.isArray(meta.items) ? (meta.items as TriageItem[]) : [],
    controls: Array.isArray(meta.controls) ? (meta.controls as QcControl[]) : [],
    auto_navigate: meta.auto_navigate !== false,
    status: 'pending',
  }
}

/** Build an official `@ag-ui/core` `ResumeEntry` payload for `/api/agui/interrupts/{id}/resolve`. */
export function toAguiResumeEntry(
  interruptId: string,
  page: string,
  status: 'resolved' | 'cancelled',
  payload: Record<string, unknown>,
): ResumeEntry {
  return {
    interruptId,
    status,
    payload,
    metadata: { page },
  }
}

/** Compute a padded genomic window framing a candidate triage item (handles same-chrom loops and `chrom="*"`). */
export function triageTargetLocus(item: TriageItem, chroms: ChromExtent[]): Locus | null {
  if (!item.chrom) return null
  if (item.chrom === GENOME) {
    const total = chroms.reduce((acc, c) => acc + Math.max(0, c.end - c.start), 0)
    return total > 0 ? { chrom: GENOME, start: 0, end: total } : null
  }
  const c = chroms.find((x) => x.name === item.chrom)
  if (!c || item.start === undefined || !Number.isFinite(item.start)) return null
  let lo = item.start
  let hi = item.end !== undefined && Number.isFinite(item.end) ? Math.max(lo + 1, item.end) : lo + 1
  if ((!item.chrom2 || item.chrom2 === item.chrom) && item.start2 !== undefined && Number.isFinite(item.start2)) {
    const e2 = item.end2 !== undefined && Number.isFinite(item.end2) ? Math.max(item.start2 + 1, item.end2) : item.start2 + 1
    lo = Math.min(lo, item.start2)
    hi = Math.max(hi, e2)
  }
  const rawSpan = Math.max(1000, hi - lo)
  const pad = Math.round(rawSpan * 0.35)
  return clampLocus({ chrom: item.chrom, start: lo - pad, end: hi + pad }, c)
}

/** Build a transient `VisualAnnotation` highlighting the active triage candidate across open views. */
export function triageItemToPreviewAnnotation(item: TriageItem | undefined, datasetId: string | null): VisualAnnotation | null {
  if (!item || !datasetId) return null
  const hasGenomic = !!item.chrom && typeof item.start === 'number' && Number.isFinite(item.start)
  const hasPair = hasGenomic && typeof item.start2 === 'number' && Number.isFinite(item.start2)
  const hasCell = !!item.cell_id || (Array.isArray(item.cells) && item.cells.length > 0)
  if (!hasGenomic && !hasCell) return null
  return {
    id: '__triage_preview__',
    dataset_id: datasetId,
    author: 'agent',
    kind: hasPair ? 'matrix_box' : hasGenomic ? 'locus' : 'cell',
    label: `Review: ${item.label}`,
    note: item.note ?? null,
    color: TRIAGE_PREVIEW_COLOR,
    created_at: 0,
    ...(hasGenomic
      ? {
          chrom: item.chrom!,
          start: Math.round(item.start!),
          end: Math.round(item.end !== undefined && Number.isFinite(item.end) ? Math.max(item.start! + 1, item.end) : item.start! + 1),
        }
      : {}),
    ...(hasPair
      ? {
          chrom2: item.chrom2 || item.chrom!,
          start2: Math.round(item.start2!),
          end2: Math.round(item.end2 !== undefined && Number.isFinite(item.end2) ? Math.max(item.start2! + 1, item.end2) : item.start2! + 1),
        }
      : {}),
    ...(item.cell_id ? { cell_id: item.cell_id } : {}),
    ...(item.cells?.length ? { cells: item.cells } : {}),
  }
}

/** Next undecided candidate index after marking `currentIndex`, wrapping once if needed. */
export function nextUndecidedIndex(items: TriageItem[], draft: Record<string, TriageEntryDraft>, currentIndex: number): number {
  const n = items.length
  if (n <= 1) return 0
  for (let offset = 1; offset < n; offset++) {
    const idx = (currentIndex + offset) % n
    if (!draft[items[idx].id]?.decision) return idx
  }
  return Math.min(n - 1, currentIndex + 1)
}

/** Summarize current triage draft counts and ordered payload for `/resolve`. */
export function summarizeTriageDraft(items: TriageItem[], draft: Record<string, TriageEntryDraft>) {
  let accepted = 0
  let rejected = 0
  let unsure = 0
  let undecided = 0
  const decisions = items.map((it) => {
    const d = draft[it.id]?.decision ?? null
    const note = draft[it.id]?.note?.trim() || undefined
    if (d === 'accept') accepted++
    else if (d === 'reject') rejected++
    else if (d === 'unsure') unsure++
    else undecided++
    return {
      id: it.id,
      decision: (d ?? 'unsure') as TriageDecision,
      ...(note ? { note } : {}),
    }
  })
  return { accepted, rejected, unsure, undecided, decisions }
}

/** Initial QC control values populated from control defaults. */
export function initialQcValues(controls: QcControl[]): Record<string, number | string | boolean> {
  const out: Record<string, number | string | boolean> = {}
  for (const c of controls) {
    if (c.kind === 'slider' || c.kind === 'number') {
      const def = typeof c.default === 'number' && Number.isFinite(c.default) ? c.default : (c.min ?? 0)
      const lo = c.min ?? -Infinity
      const hi = c.max ?? Infinity
      out[c.key] = Math.max(lo, Math.min(hi, def))
    } else if (c.kind === 'boolean') {
      out[c.key] = Boolean(c.default)
    } else {
      out[c.key] = String(c.default ?? c.options?.[0]?.value ?? '')
    }
  }
  return out
}

/** Evaluate live cell-filtering preview across controls that declare `preview_field`. */
export function evaluateQcPreview(
  controls: QcControl[],
  values: Record<string, number | string | boolean>,
  cellIds: readonly string[],
  getFieldValues: (field: string) => Map<string, CellValue> | undefined,
): { active: boolean; missingFields: string[]; matchedCells: string[]; totalCells: number } {
  const bound = controls.filter((c) => !!c.preview_field)
  if (!bound.length || !cellIds.length) {
    return { active: false, missingFields: [], matchedCells: [], totalCells: cellIds.length }
  }
  const missingFields: string[] = []
  for (const c of bound) {
    if (!getFieldValues(c.preview_field!)) missingFields.push(c.preview_field!)
  }
  if (missingFields.length) {
    return { active: true, missingFields, matchedCells: [], totalCells: cellIds.length }
  }
  const matched: string[] = []
  for (const cid of cellIds) {
    let ok = true
    for (const c of bound) {
      const map = getFieldValues(c.preview_field!)!
      const cellVal = map.get(cid)
      const target = values[c.key]
      const op = c.preview_op ?? (c.kind === 'slider' || c.kind === 'number' ? '>=' : '==')
      if (op === '==') {
        if (String(cellVal ?? '') !== String(target)) {
          ok = false
          break
        }
      } else {
        const numCell = typeof cellVal === 'number' ? cellVal : NaN
        const numTarget = Number(target)
        if (!Number.isFinite(numCell) || !Number.isFinite(numTarget)) {
          ok = false
          break
        }
        if (op === '>=' && !(numCell >= numTarget)) {
          ok = false
          break
        }
        if (op === '<=' && !(numCell <= numTarget)) {
          ok = false
          break
        }
      }
    }
    if (ok) matched.push(cid)
  }
  return { active: true, missingFields: [], matchedCells: matched, totalCells: cellIds.length }
}

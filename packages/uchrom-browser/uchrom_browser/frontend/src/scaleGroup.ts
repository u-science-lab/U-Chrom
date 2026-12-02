/**
 * Cross-row / cross-pane colour-scale synchronization (`scaleGroup`) and
 * quantitative range diagnostics (`nanFraction`, `clippedLowFraction`,
 * `clippedHighFraction`).  Pure functions — unit-tested without DOM.
 */

export type ScaleFamily = 'matrix' | 'track'

export interface ScaleEntry {
  id: string
  datasetId: string | null
  family: ScaleFamily
  scaleGroup: string
  range: [number, number]
  diverging: boolean
}

export interface RowDiagnostic {
  id: string
  paneId: string
  kind: string
  min: number
  max: number
  cmap?: string
  log?: boolean
  scaleGroup?: string | null
  nanFraction: number
  clippedLowFraction: number
  clippedHighFraction: number
}

/**
 * Compute the joint range across all currently mounted entries sharing
 * `(datasetId, family, scaleGroup)`.  Returns `selfAuto` when `scaleGroup`
 * is unset.
 */
export function jointScaleRange(
  entries: Record<string, ScaleEntry>,
  selfId: string,
  selfAuto: [number, number],
  scaleGroup: string | null | undefined,
  datasetId: string | null | undefined,
  family: ScaleFamily,
  diverging: boolean,
): [number, number] {
  const sg = scaleGroup?.trim()
  if (!sg) return selfAuto
  let lo = selfAuto[0]
  let hi = selfAuto[1]
  let anyDiv = diverging
  for (const e of Object.values(entries)) {
    if (e.id === selfId) continue
    if (e.scaleGroup !== sg || e.family !== family || e.datasetId !== (datasetId ?? null)) continue
    lo = Math.min(lo, e.range[0])
    hi = Math.max(hi, e.range[1])
    if (e.diverging) anyDiv = true
  }
  if (!Number.isFinite(lo)) lo = 0
  if (!Number.isFinite(hi) || hi <= lo) hi = lo + 1
  if (anyDiv) {
    const m = Math.max(Math.abs(lo), Math.abs(hi))
    if (m > 0) return [-m, m]
  }
  return [lo, hi]
}

/** Quantitative missingness and clipping fractions for numeric matrix / track arrays. */
export function computeValueDiagnostics(
  values: ArrayLike<number | null | undefined>,
  range: [number, number],
): { nanFraction: number; clippedLowFraction: number; clippedHighFraction: number } {
  const n = values.length
  if (n === 0) return { nanFraction: 1, clippedLowFraction: 0, clippedHighFraction: 0 }
  let nanCount = 0
  let finiteCount = 0
  let lowCount = 0
  let highCount = 0
  const [lo, hi] = range
  for (let i = 0; i < n; i++) {
    const v = values[i]
    if (typeof v !== 'number' || !Number.isFinite(v)) {
      nanCount++
      continue
    }
    finiteCount++
    if (v < lo) lowCount++
    if (v > hi) highCount++
  }
  return {
    nanFraction: nanCount / n,
    clippedLowFraction: finiteCount > 0 ? lowCount / finiteCount : 0,
    clippedHighFraction: finiteCount > 0 ? highCount / finiteCount : 0,
  }
}

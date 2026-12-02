/**
 * Pure visual-diagnostic summary helpers for `capture_view(include_diagnostics=true)`.
 */

import type { RowDiagnostic } from './scaleGroup'

export interface CaptureDiagnostics {
  pane: string
  type: string
  locus?: { chrom: string; start: number; end: number } | null
  effective_ranges: Array<{
    id: string
    kind: string
    min: number
    max: number
    cmap?: string
    log?: boolean
    scale_group?: string | null
    nan_fraction: number
    clipped_low_fraction: number
    clipped_high_fraction: number
  }>
  nan_fraction: number | null
  clipped_low_fraction: number | null
  clipped_high_fraction: number | null
  visible_n_cells: number
  selected_n_cells: number
  canvas_non_bg_fraction: number | null
  camera?: {
    position: [number, number, number]
    quaternion: [number, number, number, number]
    target: [number, number, number]
  }
  warnings: string[]
}

export function buildDiagnosticsSummary(opts: {
  paneId: string
  paneType: string
  locus: { chrom: string; start: number; end: number } | null
  rows: RowDiagnostic[]
  visibleCells: number
  selectedCells: number
  canvasNonBgFraction: number | null
  camera?: CaptureDiagnostics['camera']
}): CaptureDiagnostics {
  const effective_ranges = opts.rows.map((r) => ({
    id: r.id,
    kind: r.kind,
    min: r.min,
    max: r.max,
    ...(r.cmap ? { cmap: r.cmap } : {}),
    ...(r.log !== undefined ? { log: r.log } : {}),
    ...(r.scaleGroup ? { scale_group: r.scaleGroup } : {}),
    nan_fraction: Number(r.nanFraction.toFixed(6)),
    clipped_low_fraction: Number(r.clippedLowFraction.toFixed(6)),
    clipped_high_fraction: Number(r.clippedHighFraction.toFixed(6)),
  }))

  const nanMax = effective_ranges.length ? Math.max(...effective_ranges.map((r) => r.nan_fraction)) : null
  const lowMax = effective_ranges.length ? Math.max(...effective_ranges.map((r) => r.clipped_low_fraction)) : null
  const highMax = effective_ranges.length ? Math.max(...effective_ranges.map((r) => r.clipped_high_fraction)) : null

  const warnings: string[] = []
  if (effective_ranges.some((r) => r.nan_fraction >= 1)) warnings.push('all_nan')
  else if (effective_ranges.some((r) => r.nan_fraction > 0.8)) warnings.push('high_nan_fraction')
  if (effective_ranges.some((r) => r.clipped_high_fraction > 0.25)) warnings.push('scale_saturated_high')
  if (effective_ranges.some((r) => r.clipped_low_fraction > 0.25)) warnings.push('scale_saturated_low')
  if (opts.canvasNonBgFraction !== null && opts.canvasNonBgFraction === 0) warnings.push('blank_render')

  return {
    pane: opts.paneId,
    type: opts.paneType,
    locus: opts.locus,
    effective_ranges,
    nan_fraction: nanMax,
    clipped_low_fraction: lowMax,
    clipped_high_fraction: highMax,
    visible_n_cells: opts.visibleCells,
    selected_n_cells: opts.selectedCells,
    canvas_non_bg_fraction: opts.canvasNonBgFraction === null ? null : Number(opts.canvasNonBgFraction.toFixed(6)),
    ...(opts.camera ? { camera: opts.camera } : {}),
    warnings,
  }
}

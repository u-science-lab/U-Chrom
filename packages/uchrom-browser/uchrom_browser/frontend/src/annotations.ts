/**
 * Cross-scale bidirectional visual annotations (`VisualAnnotation`) and pure
 * coordinate projection helpers across Matrix (`yOff`-aware), Genome
 * (`triangle` / `window` / `square` + `flip` + `chrom="*"`), Scatter
 * (`Spatial` `yDown` & `Embedding`), and 3-D (`entry.placed` geometry).
 */

import { GENOME, genomeToChrom, type ChromExtent, type Locus } from './genome'
import type { TriangleGeom } from './genomeRows'
import { matrixViewport } from './matrix'
import type { Plot, View2D } from './render/embedding'
import type { Geometry, GenomeChrom } from './types'

export type MatrixViewport = ReturnType<typeof matrixViewport>

export type AnnotationKind = 'locus' | 'matrix_box' | 'cell' | 'spatial_box' | 'point_3d'
export type AnnotationAuthor = 'user' | 'agent'

export const MAX_ANNOTATIONS_PER_DATASET = 200
export const MAX_ANNOTATION_LABEL_LEN = 160
export const MAX_ANNOTATION_NOTE_LEN = 1000
export const MAX_ANNOTATION_CELLS = 50_000

export const DEFAULT_USER_ANNOTATION_COLOR = '#f59e0b'
export const DEFAULT_AGENT_ANNOTATION_COLOR = '#38bdf8'
export const TRIAGE_PREVIEW_COLOR = '#f472b6'

export interface VisualAnnotation {
  id: string
  dataset_id: string
  author: AnnotationAuthor
  kind: AnnotationKind
  label: string
  note: string | null
  color: string
  created_at: number
  chrom?: string | null
  start?: number | null
  end?: number | null
  chrom2?: string | null
  start2?: number | null
  end2?: number | null
  cell_id?: string | null
  cells?: string[] | null
  space?: string | null
  x?: number | null
  y?: number | null
  x2?: number | null
  y2?: number | null
  position?: [number, number, number] | null
}

let nextAnnSeq = 1

function finiteOrNull(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}

function cleanText(v: unknown, name: string, maxLen: number, required: boolean): string | null {
  if (v === undefined || v === null) {
    if (required) throw new Error(`${name} must be a non-empty string`)
    return null
  }
  const s = String(v).trim()
  if (required && !s) throw new Error(`${name} must be a non-empty string`)
  if (s.length > maxLen) throw new Error(`${name} exceeds maximum length (${maxLen})`)
  return s || null
}

export function normalizeAnnotationInput(raw: Record<string, unknown>, datasetId: string): VisualAnnotation {
  const label = cleanText(raw.label, 'label', MAX_ANNOTATION_LABEL_LEN, true)!
  const note = cleanText(raw.note, 'note', MAX_ANNOTATION_NOTE_LEN, false)
  const author: AnnotationAuthor = raw.author === 'user' ? 'user' : 'agent'

  const chrom = typeof raw.chrom === 'string' && raw.chrom.trim() ? raw.chrom.trim() : null
  let start = finiteOrNull(raw.start)
  let end = finiteOrNull(raw.end)
  if (chrom && start !== null) {
    start = Math.max(0, Math.round(start))
    end = end !== null ? Math.max(0, Math.round(end)) : start + 1
    if (end < start) [start, end] = [end, start]
    if (end === start) end = start + 1
  }

  let chrom2 = typeof raw.chrom2 === 'string' && raw.chrom2.trim() ? raw.chrom2.trim() : null
  let start2 = finiteOrNull(raw.start2)
  let end2 = finiteOrNull(raw.end2)
  if (start2 !== null) {
    chrom2 = chrom2 ?? chrom
    start2 = Math.max(0, Math.round(start2))
    end2 = end2 !== null ? Math.max(0, Math.round(end2)) : start2 + 1
    if (end2 < start2) [start2, end2] = [end2, start2]
    if (end2 === start2) end2 = start2 + 1
  }

  const cell_id = typeof raw.cell_id === 'string' && raw.cell_id.trim() ? raw.cell_id.trim() : null
  const cells = Array.isArray(raw.cells) ? raw.cells.map(String).filter(Boolean) : null
  if (cells && cells.length > MAX_ANNOTATION_CELLS) {
    throw new Error(`cells exceeds maximum length (${MAX_ANNOTATION_CELLS})`)
  }
  let space = typeof raw.space === 'string' && raw.space.trim() ? raw.space.trim() : null
  if (space && /^embedding:[^:]+$/.test(space)) {
    space = `${space}:0,1`
  }

  let x = finiteOrNull(raw.x)
  let y = finiteOrNull(raw.y)
  let x2 = finiteOrNull(raw.x2)
  let y2 = finiteOrNull(raw.y2)
  if (x !== null && x2 !== null && x2 < x) [x, x2] = [x2, x]
  if (y !== null && y2 !== null && y2 < y) [y, y2] = [y2, y]

  let position: [number, number, number] | null = null
  if (Array.isArray(raw.position) && raw.position.length === 3) {
    const p0 = finiteOrNull(raw.position[0])
    const p1 = finiteOrNull(raw.position[1])
    const p2 = finiteOrNull(raw.position[2])
    if (p0 !== null && p1 !== null && p2 !== null) position = [p0, p1, p2]
  }

  let kind = raw.kind as AnnotationKind | undefined
  if (!kind) {
    if (position && !chrom) kind = 'point_3d'
    else if (x !== null && y !== null && x2 !== null && y2 !== null) kind = 'spatial_box'
    else if (chrom && start !== null && start2 !== null) kind = 'matrix_box'
    else if (chrom && start !== null) kind = 'locus'
    else if (cell_id || (cells && cells.length)) kind = 'cell'
    else if (position) kind = 'point_3d'
  }
  if (!kind || !['locus', 'matrix_box', 'cell', 'spatial_box', 'point_3d'].includes(kind)) {
    throw new Error('annotation requires valid anchor coordinates (chrom/start, cell_id/cells, spatial x/y/x2/y2, or 3D position)')
  }
  if (kind === 'locus' && (!chrom || start === null)) {
    throw new Error('locus annotation requires chrom and finite start')
  }
  if (kind === 'matrix_box' && (!chrom || start === null || !chrom2 || start2 === null)) {
    throw new Error('matrix_box annotation requires chrom, start, chrom2, and start2')
  }
  if (kind === 'cell' && !cell_id && !(cells && cells.length)) {
    throw new Error('cell annotation requires cell_id or non-empty cells list')
  }
  if (kind === 'spatial_box' && (x === null || y === null || x2 === null || y2 === null || !space)) {
    throw new Error('spatial_box annotation requires space and finite x, y, x2, and y2')
  }
  if (kind === 'point_3d' && !position) {
    throw new Error('point_3d annotation requires a finite 3-element position [x, y, z]')
  }

  const color =
    typeof raw.color === 'string' && /^#[0-9a-fA-F]{3,8}$/.test(raw.color.trim())
      ? raw.color.trim()
      : author === 'user'
        ? DEFAULT_USER_ANNOTATION_COLOR
        : DEFAULT_AGENT_ANNOTATION_COLOR

  const id = typeof raw.id === 'string' && raw.id.trim() ? raw.id.trim() : `ann_${Date.now().toString(36)}_${nextAnnSeq++}`

  return {
    id,
    dataset_id: datasetId,
    author,
    kind,
    label,
    note,
    color,
    created_at: typeof raw.created_at === 'number' ? raw.created_at : Date.now(),
    ...(chrom ? { chrom, start, end } : {}),
    ...(chrom2 && start2 !== null ? { chrom2, start2, end2 } : {}),
    ...(cell_id ? { cell_id } : {}),
    ...(cells && cells.length ? { cells } : {}),
    ...(space ? { space } : {}),
    ...(x !== null && y !== null ? { x, y, ...(x2 !== null && y2 !== null ? { x2, y2 } : {}) } : {}),
    ...(position ? { position } : {}),
  }
}

/** Map a chromosome-local (or whole-genome `*`) span onto the active axis (`locusChrom`). */
export function toAxisSpan(
  chrom: string | null | undefined,
  start: number | null | undefined,
  end: number | null | undefined,
  locusChrom: string,
  layout?: GenomeChrom[],
): [number, number] | null {
  if (!chrom || start === null || start === undefined || !Number.isFinite(start)) return null
  const hi = end !== null && end !== undefined && Number.isFinite(end) ? Math.max(start + 1, end) : start + 1
  if (locusChrom === GENOME) {
    if (chrom === GENOME) return [start, hi]
    const entry = layout?.find((c) => c.name === chrom)
    if (!entry) return null
    return [entry.offset + start, entry.offset + hi]
  }
  if (chrom === locusChrom) return [start, hi]
  if (chrom === GENOME && layout?.length) {
    const a = genomeToChrom(layout, start)
    const b = genomeToChrom(layout, hi - 1)
    if (a && b && a.chrom === locusChrom && b.chrom === locusChrom) {
      return [a.pos, Math.max(a.pos + 1, b.pos + 1)]
    }
  }
  return null
}

export interface MatrixScreenBox {
  x0: number
  y0: number
  x1: number
  y1: number
  mirror: boolean
  isBand: boolean
}

/** Project a genomic annotation onto `MatrixView`'s actual two-axis `MatrixViewport` (respecting `yOff` and `chrom="*"`). */
export function projectAnnotationToMatrix(
  ann: VisualAnnotation,
  locusChrom: string,
  vp: MatrixViewport,
  width: number,
  height: number,
  layout?: GenomeChrom[],
): MatrixScreenBox[] {
  const xSpan = toAxisSpan(ann.chrom, ann.start, ann.end, locusChrom, layout)
  if (!xSpan) return []
  const X = (bp: number) => (bp - vp.xStart) / vp.bpPerPx
  const Y = (bp: number) => (bp - vp.yStart) / vp.bpPerPx

  if (ann.start2 === null || ann.start2 === undefined) {
    const sx0 = X(xSpan[0])
    const sx1 = X(xSpan[1])
    if (sx1 < 0 || sx0 > width) return []
    return [{ x0: sx0, x1: sx1, y0: 0, y1: height, mirror: false, isBand: true }]
  }

  const ySpan = toAxisSpan(ann.chrom2 ?? ann.chrom, ann.start2, ann.end2, locusChrom, layout)
  if (!ySpan) return []
  const out: MatrixScreenBox[] = []
  const pushBox = (ax0: number, ax1: number, ay0: number, ay1: number, mirror: boolean) => {
    const sx0 = X(ax0)
    const sx1 = X(ax1)
    const sy0 = Y(ay0)
    const sy1 = Y(ay1)
    if (sx1 < 0 || sx0 > width || sy1 < 0 || sy0 > height) return
    out.push({ x0: sx0, x1: sx1, y0: sy0, y1: sy1, mirror, isBand: false })
  }
  pushBox(xSpan[0], xSpan[1], ySpan[0], ySpan[1], false)
  // Off-diagonal symmetric partner
  if (Math.abs(xSpan[0] - ySpan[0]) > 1 || Math.abs(xSpan[1] - ySpan[1]) > 1) {
    pushBox(ySpan[0], ySpan[1], xSpan[0], xSpan[1], true)
  }
  return out
}

/** Invert a screen drag rectangle on `MatrixView` back into canonical genomic coordinates. */
export function invertMatrixSelection(
  px0: number,
  py0: number,
  px1: number,
  py1: number,
  locusChrom: string,
  vp: MatrixViewport,
  ext?: ChromExtent,
  layout?: GenomeChrom[],
): { chrom: string; start: number; end: number; chrom2: string; start2: number; end2: number } | null {
  const sx0 = Math.min(px0, px1)
  const sx1 = Math.max(px0, px1)
  const sy0 = Math.min(py0, py1)
  const sy1 = Math.max(py0, py1)
  const clampBp = (bp: number) => Math.round(Math.max(ext?.start ?? 0, Math.min(ext?.end ?? Infinity, bp)))
  const gx0 = clampBp(vp.xStart + sx0 * vp.bpPerPx)
  const gx1 = Math.max(gx0 + 1, clampBp(vp.xStart + sx1 * vp.bpPerPx))
  const gy0 = clampBp(vp.yStart + sy0 * vp.bpPerPx)
  const gy1 = Math.max(gy0 + 1, clampBp(vp.yStart + sy1 * vp.bpPerPx))

  if (locusChrom === GENOME && layout?.length) {
    // gx1 and gy1 are exclusive endpoints; decode the last included bp via (end - 1) so [80, 90) stays [80, 90).
    const cx0 = genomeToChrom(layout, gx0)
    const cx1 = genomeToChrom(layout, Math.max(gx0, gx1 - 1))
    const cy0 = genomeToChrom(layout, gy0)
    const cy1 = genomeToChrom(layout, Math.max(gy0, gy1 - 1))
    if (cx0 && cx1 && cy0 && cy1 && cx0.chrom === cx1.chrom && cy0.chrom === cy1.chrom) {
      return {
        chrom: cx0.chrom,
        start: Math.min(cx0.pos, cx1.pos),
        end: Math.max(cx0.pos, cx1.pos) + 1,
        chrom2: cy0.chrom,
        start2: Math.min(cy0.pos, cy1.pos),
        end2: Math.max(cy0.pos, cy1.pos) + 1,
      }
    }
  }
  return { chrom: locusChrom, start: gx0, end: gx1, chrom2: locusChrom, start2: gy0, end2: gy1 }
}

/** Project a 2-D genomic pair onto a `GenomeView` `MatrixRow` (`triangle`, `window`, or `square`), returning polygon vertices. */
export function projectAnnotationToGenomeMatrixRow(
  ann: VisualAnnotation,
  locus: Locus,
  width: number,
  height: number,
  geom: TriangleGeom,
  shape: 'triangle' | 'window' | 'square',
  layout?: GenomeChrom[],
): [number, number][] | null {
  const s1 = toAxisSpan(ann.chrom, ann.start, ann.end, locus.chrom, layout)
  if (!s1) return null
  const s2 =
    ann.start2 !== null && ann.start2 !== undefined
      ? toAxisSpan(ann.chrom2 ?? ann.chrom, ann.start2, ann.end2, locus.chrom, layout)
      : s1
  if (!s2) return null

  const span = locus.end - locus.start
  if (!(span > 0) || !(width > 0) || !(height > 0)) return null

  if (shape === 'square') {
    const sx = (bp: number) => ((bp - locus.start) / span) * width
    const sy = (bp: number) => ((bp - locus.start) / span) * height
    const x0 = sx(s1[0])
    const x1 = sx(s1[1])
    const y0 = sy(s2[0])
    const y1 = sy(s2[1])
    if (x1 < 0 || x0 > width || y1 < 0 || y0 > height) return null
    return [
      [x0, y0],
      [x1, y0],
      [x1, y1],
      [x0, y1],
    ]
  }

  // Upper-triangle canonical ordering: loSpan <= hiSpan
  const mid1 = (s1[0] + s1[1]) / 2
  const mid2 = (s2[0] + s2[1]) / 2
  let [loSpan, hiSpan] = mid1 <= mid2 ? [s1, s2] : [s2, s1]

  if (shape === 'triangle') {
    // `rasterTriangle` (`withinWindow=true`) only draws pairs whose both anchors lie inside `[locus.start, locus.end)`.
    const cl0 = Math.max(locus.start, loSpan[0])
    const cl1 = Math.min(locus.end, loSpan[1])
    const ch0 = Math.max(locus.start, hiSpan[0])
    const ch1 = Math.min(locus.end, hiSpan[1])
    if (cl1 <= cl0 || ch1 <= ch0) return null
    loSpan = [cl0, cl1]
    hiSpan = [ch0, ch1]
  }
  if (geom.maxDist !== null && geom.maxDist > 0) {
    const minSep = Math.max(0, hiSpan[0] - loSpan[1])
    if (minSep > geom.maxDist) return null
  }

  const toPt = (a: number, b: number): [number, number] => {
    const lo = Math.min(a, b)
    const hi = Math.max(a, b)
    const x = ((lo + hi) / 2 - geom.start) / geom.bpPerPx
    const halfPx = (hi - lo) / (2 * geom.bpPerPx)
    const t = halfPx / (geom.k || 1)
    const y = geom.flip ? t : height - t
    return [x, y]
  }

  const pts: [number, number][] = [
    toPt(loSpan[0], hiSpan[0]),
    toPt(loSpan[1], hiSpan[0]),
    toPt(loSpan[1], hiSpan[1]),
    toPt(loSpan[0], hiSpan[1]),
  ]

  const xs = pts.map((p) => p[0])
  const ys = pts.map((p) => p[1])
  if (Math.max(...xs) < -20 || Math.min(...xs) > width + 20) return null
  if (Math.max(...ys) < -20 || Math.min(...ys) > height + 20) return null
  return pts
}

/** Project a data-space box `(x, y) - (x2, y2)` through `Plot + View2D` (handles `Spatial` `yDown` and `Embedding` `yUp`). */
export function projectScatterBox(
  x: number,
  y: number,
  x2: number,
  y2: number,
  plot: Plot,
  zoom: View2D,
): { x: number; y: number; w: number; h: number } {
  const sx1 = zoom.tx + zoom.k * plot.sx(x)
  const sx2 = zoom.tx + zoom.k * plot.sx(x2)
  const sy1 = zoom.ty + zoom.k * plot.sy(y)
  const sy2 = zoom.ty + zoom.k * plot.sy(y2)
  const left = Math.min(sx1, sx2)
  const top = Math.min(sy1, sy2)
  return { x: left, y: top, w: Math.abs(sx2 - sx1), h: Math.abs(sy2 - sy1) }
}

/** Invert a screen pixel `(sx, sy)` back into `Embedding` / `Spatial` data coordinates (respecting `yDown` and `zoom`). */
export function invertScatterPoint(sx: number, sy: number, plot: Plot, zoom: View2D): [number, number] {
  const ux = (sx - zoom.tx) / (zoom.k || 1)
  const uy = (sy - zoom.ty) / (zoom.k || 1)
  const { x0, x1, y0, y1 } = plot.bounds
  const px0 = plot.sx(x0)
  const px1 = plot.sx(x1)
  const py0 = plot.sy(y0)
  const py1 = plot.sy(y1)
  const dx = px1 !== px0 ? x0 + ((ux - px0) / (px1 - px0)) * (x1 - x0) : x0
  const dy = py1 !== py0 ? y0 + ((uy - py0) / (py1 - py0)) * (y1 - y0) : y0
  return [dx, dy]
}

/**
 * Check whether a scatter/spatial annotation belongs to the active 2-D scatter
 * projection (`spatial:<key>:<region>` or `embedding:<key>:<d0>,<d1>`).
 * Legacy `embedding:<key>` (or `<key>`) without an explicit dimension suffix
 * matches ONLY the primary `(0, 1)` component pair and never leaks onto `(0, 2)` / `(1, 2)`.
 */
export function matchesScatterAnnotationSpace(
  ann: Pick<VisualAnnotation, 'kind' | 'space'>,
  opts: {
    isSpatial: boolean
    key: string | null
    region?: string | null
    dims?: readonly [number, number]
  },
): boolean {
  const sp = ann.space?.trim() || null
  if (!sp) return ann.kind !== 'spatial_box'
  if (opts.isSpatial) {
    if (!opts.key) return false
    const exact = `spatial:${opts.key}:${opts.region ?? ''}`
    return sp === exact || sp === `spatial:${opts.key}`
  }
  if (!opts.key) return false
  const [d0, d1] = opts.dims ?? [0, 1]
  if (sp === `embedding:${opts.key}:${d0},${d1}`) return true
  if ((sp === `embedding:${opts.key}` || sp === opts.key) && d0 === 0 && d1 === 1) return true
  return false
}

export interface Resolved3dAnchor {
  id: string
  label: string
  color: string
  primary: [number, number, number]
  secondary?: [number, number, number] | null
}

function centroidInPlacedGeometry(
  geometries: Geometry[],
  chrom: string,
  start: number,
  end: number,
  targetCell: string | null,
  hiddenChroms: ReadonlySet<string>,
): [number, number, number] | null {
  if (hiddenChroms.has(chrom)) return null
  let sx = 0
  let sy = 0
  let sz = 0
  let n = 0
  for (const g of geometries) {
    const segs = g.header.segments
    for (let s = 0; s < segs.length; s++) {
      const seg = segs[s]
      if (seg.chrom !== chrom) continue
      if (targetCell !== null && seg.cell_id !== null && seg.cell_id !== targetCell) continue
      const lo = g.offsets[s]
      const hi = g.offsets[s + 1]
      for (let i = lo; i < hi; i++) {
        const bStart = g.starts[i]
        const bEnd = i + 1 < hi ? Math.max(bStart + 1, g.starts[i + 1]) : Math.max(bStart + 1, seg.end)
        if (bStart < end && bEnd > start) {
          const px = g.positions[3 * i]
          const py = g.positions[3 * i + 1]
          const pz = g.positions[3 * i + 2]
          if (Number.isFinite(px) && Number.isFinite(py) && Number.isFinite(pz)) {
            sx += px
            sy += py
            sz += pz
            n++
          }
        }
      }
    }
  }
  if (n > 0) return [sx / n, sy / n, sz / n]

  // Nearest-bin fallback when [start, end) is narrower than a single bin width
  let bestDist = Infinity
  let bestPt: [number, number, number] | null = null
  const mid = 0.5 * (start + end)
  for (const g of geometries) {
    const segs = g.header.segments
    for (let s = 0; s < segs.length; s++) {
      const seg = segs[s]
      if (seg.chrom !== chrom) continue
      if (targetCell !== null && seg.cell_id !== null && seg.cell_id !== targetCell) continue
      if (end < seg.start || start > seg.end) continue
      for (let i = g.offsets[s]; i < g.offsets[s + 1]; i++) {
        const d = Math.abs(g.starts[i] - mid)
        if (d < bestDist) {
          const px = g.positions[3 * i]
          const py = g.positions[3 * i + 1]
          const pz = g.positions[3 * i + 2]
          if (Number.isFinite(px) && Number.isFinite(py) && Number.isFinite(pz)) {
            bestDist = d
            bestPt = [px, py, pz]
          }
        }
      }
    }
  }
  return bestPt
}

/**
 * Resolve annotations against the pane's *rendered* (`entry.placed`) geometries
 * so chromosome explosion and multi-cell tiling stay 100% aligned on screen and in SVG export.
 */
export function resolve3dAnnotations(
  annotations: readonly VisualAnnotation[],
  placedGeometries: Geometry[],
  focusCell: string | null,
  pinnedCellId: string | null,
  hiddenChroms: ReadonlySet<string>,
  opts?: {
    explode?: number
    hiddenPointSets?: ReadonlySet<string>
    hiddenLabels?: Record<string, string[]>
  },
): Resolved3dAnchor[] {
  const out: Resolved3dAnchor[] = []
  for (const ann of annotations) {
    if (pinnedCellId && ann.cell_id && ann.cell_id !== pinnedCellId) continue
    if (ann.kind === 'point_3d' && ann.space?.startsWith('points:')) {
      if ((opts?.explode ?? 0) > 0) continue
      const [, setName, labelName] = ann.space.split(':')
      if (setName && opts?.hiddenPointSets?.has(setName)) continue
      if (setName && labelName && (opts?.hiddenLabels?.[setName] ?? []).includes(labelName)) continue
    }
    const targetCell = ann.cell_id ?? pinnedCellId ?? focusCell

    let primary: [number, number, number] | null = null
    let secondary: [number, number, number] | null = null

    if (ann.chrom && ann.start !== null && ann.start !== undefined && placedGeometries.length) {
      const end = ann.end ?? ann.start + 1
      primary = centroidInPlacedGeometry(placedGeometries, ann.chrom, ann.start, end, targetCell, hiddenChroms)
      if (ann.start2 !== null && ann.start2 !== undefined) {
        const ch2 = ann.chrom2 ?? ann.chrom
        const end2 = ann.end2 ?? ann.start2 + 1
        secondary = centroidInPlacedGeometry(placedGeometries, ch2, ann.start2, end2, targetCell, hiddenChroms)
      }
    } else if (ann.position) {
      primary = ann.position
    }

    if (primary) {
      out.push({
        id: ann.id,
        label: ann.label,
        color: ann.color,
        primary,
        ...(secondary ? { secondary } : {}),
      })
    }
  }
  return out
}

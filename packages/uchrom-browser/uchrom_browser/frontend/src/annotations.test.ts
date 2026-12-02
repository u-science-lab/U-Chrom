import { describe, expect, it } from 'vitest'
import {
  invertMatrixSelection,
  invertScatterPoint,
  matchesScatterAnnotationSpace,
  normalizeAnnotationInput,
  projectAnnotationToGenomeMatrixRow,
  projectAnnotationToMatrix,
  projectScatterBox,
  resolve3dAnnotations,
} from './annotations'
import { depthScale, type TriangleGeom } from './genomeRows'
import { matrixViewport } from './matrix'
import { fitPlotEqual, type View2D } from './render/embedding'
import type { Geometry, GenomeChrom } from './types'

describe('Stage 2 visual annotations & cross-scale projection', () => {
  it('normalizes kinds, clamps inverted coordinates, and enforces bounds', () => {
    const loop = normalizeAnnotationInput(
      { label: 'Loop A', chrom: 'chr1', start: 500_000, end: 400_000, start2: 1_200_000, end2: 1_300_000 },
      'ds1',
    )
    expect(loop.kind).toBe('matrix_box')
    expect(loop.start).toBe(400_000)
    expect(loop.end).toBe(500_000)
    expect(loop.chrom2).toBe('chr1')

    const pt3d = normalizeAnnotationInput({ author: 'user', label: 'Spot 1', position: [1.5, -2.0, 3.25], cell_id: 'c1' }, 'ds1')
    expect(pt3d.kind).toBe('point_3d')
    expect(pt3d.author).toBe('user')

    expect(() => normalizeAnnotationInput({ label: '' }, 'ds1')).toThrow(/label/)
    expect(() => normalizeAnnotationInput({ label: 'x'.repeat(200), chrom: 'chr1', start: 0 }, 'ds1')).toThrow(/maximum length/)
    expect(() => normalizeAnnotationInput({ kind: 'matrix_box', label: 'Missing coords' }, 'ds1')).toThrow(/matrix_box/)
    expect(() => normalizeAnnotationInput({ kind: 'spatial_box', label: 'Missing xy', space: 'embedding:pca:0,1', x: 1, y: 2 }, 'ds1')).toThrow(/spatial_box/)
    expect(() => normalizeAnnotationInput({ kind: 'spatial_box', label: 'Missing space', x: 1, y: 2, x2: 3, y2: 4 }, 'ds1')).toThrow(/spatial_box/)
    expect(() => normalizeAnnotationInput({ kind: 'point_3d', label: 'Missing pos' }, 'ds1')).toThrow(/point_3d/)

    const pcaBox = normalizeAnnotationInput({ kind: 'spatial_box', label: 'PCA Box', space: 'embedding:pca', x: 0, y: 0, x2: 1, y2: 1 }, 'ds1')
    expect(pcaBox.space).toBe('embedding:pca:0,1')
    expect(matchesScatterAnnotationSpace(pcaBox, { isSpatial: false, key: 'pca', dims: [0, 1] })).toBe(true)
    expect(matchesScatterAnnotationSpace(pcaBox, { isSpatial: false, key: 'pca', dims: [0, 2] })).toBe(false)
    expect(matchesScatterAnnotationSpace(pcaBox, { isSpatial: false, key: 'pca', dims: [1, 2] })).toBe(false)
    expect(matchesScatterAnnotationSpace({ kind: 'spatial_box', space: 'embedding:pca' }, { isSpatial: false, key: 'pca', dims: [0, 1] })).toBe(true)
    expect(matchesScatterAnnotationSpace({ kind: 'spatial_box', space: 'embedding:pca' }, { isSpatial: false, key: 'pca', dims: [0, 2] })).toBe(false)
    expect(matchesScatterAnnotationSpace({ kind: 'spatial_box', space: 'embedding:pca:1,2' }, { isSpatial: false, key: 'pca', dims: [1, 2] })).toBe(true)
    expect(matchesScatterAnnotationSpace({ kind: 'spatial_box', space: 'embedding:pca:1,2' }, { isSpatial: false, key: 'pca', dims: [0, 1] })).toBe(false)
    expect(matchesScatterAnnotationSpace({ kind: 'spatial_box', space: null }, { isSpatial: false, key: 'pca', dims: [0, 1] })).toBe(false)
    expect(matchesScatterAnnotationSpace({ kind: 'cell', space: null }, { isSpatial: false, key: 'pca', dims: [0, 1] })).toBe(true)
  })

  it('projects and inverts MatrixView selections accurately under non-zero yOff, non-square aspect, and chrom="*"', () => {
    const locus = { chrom: 'chr2', start: 1_000_000, end: 5_000_000 }
    const W = 500
    const H = 320
    const yOff = 600_000
    const vp = matrixViewport(locus, W, H, yOff)

    const ann = normalizeAnnotationInput(
      {
        label: 'Off-diag loop',
        chrom: 'chr2',
        start: 1_800_000,
        end: 2_200_000,
        chrom2: 'chr2',
        start2: 3_200_000,
        end2: 3_600_000,
      },
      'ds1',
    )
    const boxes = projectAnnotationToMatrix(ann, 'chr2', vp, W, H)
    expect(boxes.length).toBeGreaterThanOrEqual(1)
    const primary = boxes.find((b) => !b.mirror)!
    expect(primary).toBeDefined()

    const inverted = invertMatrixSelection(
      primary.x0,
      primary.y0,
      primary.x1,
      primary.y1,
      'chr2',
      vp,
      { name: 'chr2', start: 0, end: 10_000_000 },
    )!
    expect(Math.abs(inverted.start - 1_800_000)).toBeLessThanOrEqual(vp.bpPerPx)
    expect(Math.abs(inverted.end - 2_200_000)).toBeLessThanOrEqual(vp.bpPerPx)
    expect(Math.abs(inverted.start2 - 3_200_000)).toBeLessThanOrEqual(vp.bpPerPx)
    expect(Math.abs(inverted.end2 - 3_600_000)).toBeLessThanOrEqual(vp.bpPerPx)

    // Whole-genome chrom="*" layout mapping
    const layout: GenomeChrom[] = [
      { name: 'chr1', offset: 0, length: 2_000_000 },
      { name: 'chr2', offset: 2_000_000, length: 5_000_000 },
    ]
    const gVp = matrixViewport({ start: 0, end: 7_000_000 }, 500, 500, 0)
    const gBoxes = projectAnnotationToMatrix(ann, '*', gVp, 500, 500, layout)
    expect(gBoxes.length).toBe(2) // primary + mirror in whole-genome view

    // Exact exclusive-end whole-genome inversion: [80, 90) stays [80, 90), never [80, 91)
    const tinyLayout: GenomeChrom[] = [
      { name: 'chr1', offset: 0, length: 100 },
      { name: 'chr2', offset: 100, length: 100 },
    ]
    const exactVp = matrixViewport({ start: 0, end: 200 }, 200, 200, 0) // bpPerPx = 1
    const exactInv = invertMatrixSelection(80, 120, 90, 130, '*', exactVp, { name: '*', start: 0, end: 200, layout: tinyLayout }, tinyLayout)!
    expect(exactInv).toEqual({
      chrom: 'chr1',
      start: 80,
      end: 90,
      chrom2: 'chr2',
      start2: 20,
      end2: 30,
    })
  })

  it('projects loop pairs onto GenomeView triangle (flip=false/true), window, and square rows', () => {
    const locus = { chrom: 'chr1', start: 0, end: 4_000_000 }
    const W = 400
    const H = 120
    const bpPerPx = (locus.end - locus.start) / W
    const k = depthScale(null, bpPerPx, H)
    const geomUp: TriangleGeom = { start: locus.start, bpPerPx, height: H, k, flip: false, maxDist: null }
    const geomFlip: TriangleGeom = { ...geomUp, flip: true }

    const ann = normalizeAnnotationInput(
      { label: 'Peak', chrom: 'chr1', start: 1_000_000, end: 1_200_000, chrom2: 'chr1', start2: 2_000_000, end2: 2_200_000 },
      'ds1',
    )
    const polyUp = projectAnnotationToGenomeMatrixRow(ann, locus, W, H, geomUp, 'triangle')!
    const polyFlip = projectAnnotationToGenomeMatrixRow(ann, locus, W, H, geomFlip, 'triangle')!
    const polySq = projectAnnotationToGenomeMatrixRow(ann, locus, W, H, geomUp, 'square')!
    expect(polyUp).toHaveLength(4)
    expect(polyFlip).toHaveLength(4)
    expect(polySq).toHaveLength(4)
    // Flip reflects y across [0, H]: yUp + yFlip === H
    expect(polyUp[0][1] + polyFlip[0][1]).toBeCloseTo(H, 6)
    expect(polyUp[0][0]).toBeCloseTo(polyFlip[0][0], 6)

    // Anchor outside [locus.start, locus.end): omitted in 'triangle', preserved in 'window'
    const outAnchor = normalizeAnnotationInput(
      { label: 'Edge loop', chrom: 'chr1', start: 2_000_000, end: 2_200_000, chrom2: 'chr1', start2: 4_500_000, end2: 4_800_000 },
      'ds1',
    )
    expect(projectAnnotationToGenomeMatrixRow(outAnchor, locus, W, H, geomUp, 'triangle')).toBeNull()
    expect(projectAnnotationToGenomeMatrixRow(outAnchor, locus, W, H, geomUp, 'window')).not.toBeNull()

    // maxDist cutoff suppresses pairs beyond maxDist
    const cappedGeom: TriangleGeom = { ...geomUp, maxDist: 500_000 }
    expect(projectAnnotationToGenomeMatrixRow(ann, locus, W, H, cappedGeom, 'triangle')).toBeNull()
  })

  it('projects and inverts Spatial (yDown=true) and Embedding (yDown=false) boxes under zoom', () => {
    const xs = [0, 100, 200]
    const ys = [0, 50, 100]
    const zoom: View2D = { k: 2.25, tx: -35, ty: 20 }

    for (const yDown of [false, true]) {
      const plot = fitPlotEqual(xs, ys, 400, 300, 16, { yDown })!
      const box = projectScatterBox(25, 15, 140, 85, plot, zoom)
      expect(box.w).toBeGreaterThan(0)
      expect(box.h).toBeGreaterThan(0)
      const [rx0, ry0] = invertScatterPoint(box.x, yDown ? box.y : box.y + box.h, plot, zoom)
      const [rx1, ry1] = invertScatterPoint(box.x + box.w, yDown ? box.y + box.h : box.y, plot, zoom)
      expect(rx0).toBeCloseTo(25, 5)
      expect(ry0).toBeCloseTo(15, 5)
      expect(rx1).toBeCloseTo(140, 5)
      expect(ry1).toBeCloseTo(85, 5)
    }
  })

  it('resolves 3D anchors from placed geometry and respects hiddenChroms and cell scoping', () => {
    const placed: Geometry = {
      header: {
        n_points: 4,
        n_segments: 1,
        total_points: 4,
        truncated: false,
        sample: null,
        bbox: { min: [0, 0, 0], max: [30, 0, 0] },
        chrom_extent: { chr1: [0, 400_000] },
        segments: [{ trace_id: 't1', chrom: 'chr1', cell_id: 'c1', n_points: 4, start: 0, end: 400_000 }],
      },
      positions: new Float32Array([0, 1, 2, 10, 1, 2, 20, 1, 2, 30, 1, 2]),
      starts: new Uint32Array([0, 100_000, 200_000, 300_000]),
      offsets: new Uint32Array([0, 4]),
    }
    const ann = normalizeAnnotationInput(
      { label: '3D Loop', chrom: 'chr1', start: 100_000, end: 200_000, chrom2: 'chr1', start2: 300_000, end2: 400_000 },
      'ds1',
    )
    const anchors = resolve3dAnnotations([ann], [placed], 'c1', null, new Set())
    expect(anchors).toHaveLength(1)
    expect(anchors[0].primary).toEqual([10, 1, 2])
    expect(anchors[0].secondary).toEqual([30, 1, 2])

    // Hidden chromosome suppresses anchor cleanly
    expect(resolve3dAnnotations([ann], [placed], 'c1', null, new Set(['chr1']))).toHaveLength(0)

    // Sub-bin interval [90kb, 95kb) overlaps bin [0, 100kb), NOT bin [100kb, 200kb)!
    const subBin = normalizeAnnotationInput({ label: 'SubBin', chrom: 'chr1', start: 90_000, end: 95_000 }, 'ds1')
    const subResolved = resolve3dAnnotations([subBin], [placed], 'c1', null, new Set())
    expect(subResolved).toHaveLength(1)
    expect(subResolved[0].primary).toEqual([0, 1, 2])

    // Point-set 3D pin respects explode, hiddenPointSets, and hiddenLabels
    const ptPin = normalizeAnnotationInput(
      { author: 'user', kind: 'point_3d', label: 'RNA Sox2', space: 'points:rna:Sox2', position: [5, 6, 7], cell_id: 'c1' },
      'ds1',
    )
    expect(resolve3dAnnotations([ptPin], [placed], 'c1', null, new Set())).toHaveLength(1)
    expect(resolve3dAnnotations([ptPin], [placed], 'c1', null, new Set(), { explode: 0.5 })).toHaveLength(0)
    expect(resolve3dAnnotations([ptPin], [placed], 'c1', null, new Set(), { hiddenPointSets: new Set(['rna']) })).toHaveLength(0)
    expect(resolve3dAnnotations([ptPin], [placed], 'c1', null, new Set(), { hiddenLabels: { rna: ['Sox2'] } })).toHaveLength(0)
  })
})

import { describe, expect, it } from 'vitest'
import { autoRange } from './colormaps'
import { computeValueDiagnostics, jointScaleRange, type ScaleEntry } from './scaleGroup'

describe('autoRange extreme & signed ratio handling', () => {
  it('handles NaN, Infinity, constant arrays, and 6-order-of-magnitude values', () => {
    expect(autoRange([NaN, Infinity, -Infinity], 'distance')).toEqual([0, 1])
    expect(autoRange([5, 5, 5, 5], 'distance')).toEqual([5, 6])
    const wide = [1e-3, 1e-2, 1, 100, 1e3]
    const [lo, hi] = autoRange(wide, 'contacts')
    expect(lo).toBe(0)
    expect(hi).toBeGreaterThan(100)
  })

  it('keeps diverging ratio scales symmetric around 0 even when all values share a sign', () => {
    expect(autoRange([-3.5, -1.2, -0.4, NaN], 'ratio', true)).toEqual([-3.5, 3.5])
    expect(autoRange([0.2, 1.5, 2.8], 'ratio', true)).toEqual([-2.8, 2.8])
  })
})

describe('jointScaleRange across mounted scaleGroup members', () => {
  it('locks joint min/max for same (datasetId, family, scaleGroup) and ignores others', () => {
    const entries: Record<string, ScaleEntry> = {
      'P1:r1': { id: 'P1:r1', datasetId: 'd1', family: 'matrix', scaleGroup: 'gA', range: [0, 10], diverging: false },
      'P1:r2': { id: 'P1:r2', datasetId: 'd1', family: 'matrix', scaleGroup: 'gA', range: [-2, 25], diverging: false },
      'P1:r3': { id: 'P1:r3', datasetId: 'd1', family: 'matrix', scaleGroup: 'other', range: [0, 999], diverging: false },
      'P2:r1': { id: 'P2:r1', datasetId: 'd2', family: 'matrix', scaleGroup: 'gA', range: [0, 500], diverging: false },
      'P1:t1': { id: 'P1:t1', datasetId: 'd1', family: 'track', scaleGroup: 'gA', range: [0, 300], diverging: false },
    }
    expect(jointScaleRange(entries, 'P1:r1', [0, 10], 'gA', 'd1', 'matrix', false)).toEqual([-2, 25])
    // Removing P1:r2 (unmount) drops its contribution immediately
    const afterUnmount = { ...entries }
    delete afterUnmount['P1:r2']
    expect(jointScaleRange(afterUnmount, 'P1:r1', [0, 10], 'gA', 'd1', 'matrix', false)).toEqual([0, 10])
    // Diverging group symmetrizes joint bounds
    const divEntries: Record<string, ScaleEntry> = {
      'P1:r2': { id: 'P1:r2', datasetId: 'd1', family: 'matrix', scaleGroup: 'gD', range: [-12, 4], diverging: true },
    }
    expect(jointScaleRange(divEntries, 'P1:r1', [0, 5], 'gD', 'd1', 'matrix', false)).toEqual([-12, 12])
  })
})

describe('computeValueDiagnostics', () => {
  it('accurately measures all-NaN and high-clipping saturation', () => {
    expect(computeValueDiagnostics([NaN, null, undefined], [0, 1])).toEqual({
      nanFraction: 1,
      clippedLowFraction: 0,
      clippedHighFraction: 0,
    })
    const sat = computeValueDiagnostics([NaN, 10, 20, 30, 0.5], [0, 1])
    expect(sat.nanFraction).toBeCloseTo(0.2)
    expect(sat.clippedHighFraction).toBeCloseTo(0.75)
    expect(sat.clippedLowFraction).toBe(0)
  })
})

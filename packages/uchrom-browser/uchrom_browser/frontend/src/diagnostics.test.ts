import { describe, expect, it } from 'vitest'
import { buildDiagnosticsSummary } from './diagnostics'

describe('buildDiagnosticsSummary', () => {
  it('flags all_nan, high_nan_fraction, scale_saturated_high, scale_saturated_low, and blank_render', () => {
    const d1 = buildDiagnosticsSummary({
      paneId: 'P1',
      paneType: 'genome',
      locus: { chrom: 'chr1', start: 0, end: 1000 },
      rows: [
        {
          id: 'P1:r1',
          paneId: 'P1',
          kind: 'ratio',
          min: -1,
          max: 1,
          cmap: 'rdbu_r',
          log: false,
          scaleGroup: 'sg1',
          nanFraction: 0.1,
          clippedLowFraction: 0.3,
          clippedHighFraction: 0.6,
        },
        {
          id: 'P1:r2',
          paneId: 'P1',
          kind: 'distance',
          min: 0,
          max: 1,
          nanFraction: 1,
          clippedLowFraction: 0,
          clippedHighFraction: 0,
        },
      ],
      visibleCells: 10,
      selectedCells: 4,
      canvasNonBgFraction: 0,
    })
    expect(d1.warnings).toEqual(['all_nan', 'scale_saturated_high', 'scale_saturated_low', 'blank_render'])
    expect(d1.nan_fraction).toBe(1)
    expect(d1.clipped_high_fraction).toBe(0.6)
    expect(d1.effective_ranges[0].scale_group).toBe('sg1')
  })
})

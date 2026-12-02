import { describe, expect, it } from 'vitest'
import { EventType, type BaseEvent, type Interrupt as AguiInterrupt } from '@ag-ui/core'
import { verifyEvents } from '@ag-ui/client'
import { from, lastValueFrom, toArray } from 'rxjs'
import {
  evaluateQcPreview,
  fromAguiInterrupt,
  initialQcValues,
  nextUndecidedIndex,
  summarizeTriageDraft,
  toAguiResumeEntry,
  triageItemToPreviewAnnotation,
  triageTargetLocus,
  type QcControl,
  type TriageItem,
} from './triage'

describe('Stage 2 AG-UI HITL triage & QC gate helpers', () => {
  it('converts official @ag-ui/core Interrupt and ResumeEntry payloads cleanly', () => {
    const wireIntr: AguiInterrupt = {
      id: 'int_abc123',
      reason: 'triage',
      message: 'Check top loops',
      metadata: {
        page: 'p_tab1',
        dataset_id: 'ds_1',
        interrupt: {
          id: 'int_abc123',
          page: 'p_tab1',
          dataset_id: 'ds_1',
          kind: 'triage',
          title: 'Review loops',
          prompt: 'Check top loops',
          items: [{ id: 'L1', label: 'Loop 1', chrom: 'chr1', start: 100_000, end: 200_000 }],
          controls: [],
          auto_navigate: true,
          status: 'pending',
        },
      },
    }
    const active = fromAguiInterrupt(wireIntr)
    expect(active).not.toBeNull()
    expect(active!.id).toBe('int_abc123')
    expect(active!.kind).toBe('triage')
    expect(active!.items).toHaveLength(1)

    const resume = toAguiResumeEntry('int_abc123', 'p_tab1', 'resolved', {
      decisions: [{ id: 'L1', decision: 'accept' }],
    })
    expect(resume).toEqual({
      interruptId: 'int_abc123',
      status: 'resolved',
      payload: { decisions: [{ id: 'L1', decision: 'accept' }] },
      metadata: { page: 'p_tab1' },
    })
  })

  it('frames loop pairs and single intervals with clamped genomic padding', () => {
    const chroms = [{ name: 'chr1', start: 0, end: 5_000_000 }]
    const loopItem: TriageItem = {
      id: 'L1',
      label: 'Loop 1',
      chrom: 'chr1',
      start: 1_000_000,
      end: 1_200_000,
      chrom2: 'chr1',
      start2: 3_000_000,
      end2: 3_200_000,
    }
    const loc = triageTargetLocus(loopItem, chroms)!
    expect(loc.chrom).toBe('chr1')
    expect(loc.start).toBeLessThan(1_000_000)
    expect(loc.end).toBeGreaterThan(3_200_000)
    expect(loc.end).toBeLessThanOrEqual(5_000_000)

    const preview = triageItemToPreviewAnnotation(loopItem, 'ds1')!
    expect(preview.kind).toBe('matrix_box')
    expect(preview.id).toBe('__triage_preview__')
  })

  it('advances cursor to next undecided item and summarizes triage draft', () => {
    const items: TriageItem[] = [
      { id: 'a', label: 'A' },
      { id: 'b', label: 'B' },
      { id: 'c', label: 'C' },
    ]
    const draft = {
      a: { decision: 'accept' as const, note: 'strong' },
      b: { decision: null, note: '' },
      c: { decision: 'reject' as const, note: '' },
    }
    expect(nextUndecidedIndex(items, draft, 0)).toBe(1)
    expect(nextUndecidedIndex(items, { ...draft, b: { decision: 'unsure', note: '' } }, 1)).toBe(2)

    const summary = summarizeTriageDraft(items, draft)
    expect(summary.accepted).toBe(1)
    expect(summary.rejected).toBe(1)
    expect(summary.undecided).toBe(1)
    expect(summary.decisions).toEqual([
      { id: 'a', decision: 'accept', note: 'strong' },
      { id: 'b', decision: 'unsure' },
      { id: 'c', decision: 'reject' },
    ])
  })

  it('evaluates live QC cell filtering across numeric and categorical controls', () => {
    const controls: QcControl[] = [
      { key: 'min_score', label: 'Min QC Score', kind: 'slider', min: 0, max: 1, default: 0.5, preview_field: 'qc_score', preview_op: '>=' },
      { key: 'batch', label: 'Batch', kind: 'select', default: 'B1', options: [{ value: 'B1', label: 'B1' }, { value: 'B2', label: 'B2' }], preview_field: 'batch', preview_op: '==' },
    ]
    const vals = initialQcValues(controls)
    expect(vals).toEqual({ min_score: 0.5, batch: 'B1' })

    const fields: Record<string, Map<string, number | string | null>> = {
      qc_score: new Map([
        ['c1', 0.82],
        ['c2', 0.35],
        ['c3', 0.91],
        ['c4', 0.65],
      ]),
      batch: new Map([
        ['c1', 'B1'],
        ['c2', 'B1'],
        ['c3', 'B2'],
        ['c4', 'B1'],
      ]),
    }
    const res = evaluateQcPreview(controls, { min_score: 0.6, batch: 'B1' }, ['c1', 'c2', 'c3', 'c4'], (f) => fields[f])
    expect(res.active).toBe(true)
    expect(res.missingFields).toEqual([])
    expect(res.matchedCells).toEqual(['c1', 'c4'])
  })

  it('passes official @ag-ui/client verifyEvents() across interrupt pause and resumed run lifecycle', async () => {
    const stream: BaseEvent[] = [
      { type: EventType.RUN_STARTED, threadId: 'thread_p1', runId: 'run_sub1_1' },
      { type: EventType.STATE_SNAPSHOT, snapshot: { dataset: { id: 'ds1' } } },
      { type: EventType.CUSTOM, name: 'uchrom.interrupt.opened', value: { id: 'int_1' } },
      {
        type: EventType.RUN_FINISHED,
        threadId: 'thread_p1',
        runId: 'run_sub1_1',
        outcome: {
          type: 'interrupt',
          interrupts: [{ id: 'int_1', reason: 'triage', message: 'Review loops' }],
        },
      },
      {
        type: EventType.RUN_STARTED,
        threadId: 'thread_p1',
        runId: 'run_sub1_2',
        metadata: { resumedFromInterrupt: 'int_1' },
      },
      { type: EventType.CUSTOM, name: 'uchrom.interrupt.resolved', value: { id: 'int_1', status: 'resolved' } },
    ]
    const verified = await lastValueFrom(from(stream).pipe(verifyEvents(), toArray()))
    expect(verified).toHaveLength(6)
  })
})

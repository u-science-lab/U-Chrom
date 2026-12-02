import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from './api'
import { loadFieldValues } from './useOmicsLoader'
import { assertSafeKeys, buildSandboxSrcDoc, extractDatumBindings, extractWorkbenchInitialState, hasBlockedRemoteUrl, parseCustomSpec, sanitizeDataValues, sanitizeSvgMarkup, sanitizeWorkbenchSignalKey } from './customSpec'
import { getWorkspaceSnapshot, runAction } from './actions'
import { bumpFieldLoadEpoch, customSpecKey, fieldKey, getFieldLoadEpoch, useStore } from './store'
import { parseWorkspaces, removePane, workspaceOf } from './workspace'
import { DARK, type Palette } from './theme'
import { compileVegaLiteSpec, renderVegaLiteToSvgString } from './vegaRuntime'

describe('customSpec sanitization and validation', () => {
  it('sanitizes NaN and Infinity recursively', () => {
    expect(sanitizeDataValues([{ a: 1, b: NaN, c: Infinity, d: -Infinity }])).toEqual([{ a: 1, b: null, c: null, d: null }])
  })

  it('blocks remote http(s) URLs in Vega specs', () => {
    expect(hasBlockedRemoteUrl({ data: { url: 'https://evil.example/data.json' } })).toBe(true)
    expect(hasBlockedRemoteUrl({ data: { url: 'api/datasets/d1/cells' } })).toBe(false)
    expect(() => parseCustomSpec({ kind: 'vega-lite', data: { url: 'https://evil.example/x.csv' }, mark: 'point' })).toThrow(/blocked/)
  })

  it('strips scripts, foreignObject, event handlers, and javascript: URIs (including entity-encoded) from SVG', () => {
    const dirty =
      '<svg onload="alert(1)"><script>alert(2)</script><style>@import url("https://evil.example/leak.css");</style>' +
      '<foreignObject><div>bad</div></foreignObject>' +
      '<a xlink:href="javascript:alert(3)"><circle cx="5" cy="5" r="4" onclick="x()" fill="url(#localGrad)" filter="url(https://evil.example/f#x)"/></a>' +
      '<a href="java&#x73;cript:alert(4)">bad2</a>' +
      '<a href="&#106;ava&#9;script&colon;alert(5)">bad3</a>' +
      '<use href="https://evil.example/sprite.svg#x"/>' +
      '<rect x="0" y="0" width="10" height="10" style="fill:url(javascript:alert(6))"/></svg>'
    const clean = sanitizeSvgMarkup(dirty)
    expect(clean).not.toMatch(/<script/i)
    expect(clean).not.toMatch(/<style/i)
    expect(clean).not.toMatch(/<foreignObject/i)
    expect(clean).not.toMatch(/onload=/i)
    expect(clean).not.toMatch(/onclick=/i)
    expect(clean).not.toMatch(/javascript:/i)
    expect(clean).not.toMatch(/java&#x73;cript/i)
    expect(clean).not.toMatch(/&#106;/i)
    expect(clean).not.toMatch(/https:\/\/evil\.example/i)
    expect(clean).not.toMatch(/style=/i)
    expect(clean).not.toMatch(/filter=/i)
    expect(clean).toContain('fill="url(#localGrad)"')
    expect(clean).toContain('<circle')
  })

  it('extracts cell_id and locus primary-key bindings from selected datums', () => {
    const res = extractDatumBindings([
      { cell_id: 'c1', chrom: 'chr1', start: 1000, end: 2000, score: 1.5 },
      { cell_id: 'c2', chrom: 'chr1', start: 2000, end: 5000, score: 2.1 },
    ])
    expect(res.cellIds).toEqual(['c1', 'c2'])
    expect(res.locus).toEqual({ chrom: 'chr1', start: 1000, end: 5000 })
  })

  it('injects the CSP and bridge ahead of user markup including comment tricks', () => {
    const html = '<!doctype html><!-- <head><title>fake</title> --><img src="https://evil.example/x.png"><html><head><script>start()</script></head><body>hello</body></html>'
    const doc = buildSandboxSrcDoc(html, { focusCell: '</script><img>' })
    const csp = `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:;">`
    const head = doc.slice(doc.indexOf('<head>'), doc.indexOf('</head>'))
    expect(head).toContain(csp)
    expect(head).toContain('window.uchrom')
    expect(head.indexOf(csp)).toBeLessThan(head.indexOf('<script>'))
    expect(doc.indexOf(csp)).toBeLessThan(doc.indexOf('<!-- <head>'))
    expect(doc.indexOf('window.uchrom')).toBeLessThan(doc.indexOf('start()'))
    expect(doc).not.toContain('</script><img>')
    expect(doc).toContain('hello')
  })

  it('subscribes only to parent snapshots and sends the SDK commands', () => {
    const messages: unknown[] = []
    const parent = { postMessage: (message: unknown) => messages.push(message) }
    let receive: (event: unknown) => void = () => undefined
    const frame = { parent, addEventListener: (_type: string, handler: typeof receive) => { receive = handler } }
    const js = buildSandboxSrcDoc('<div>hello</div>', { threshold: 1 }).match(/<script>([\s\S]*?)<\/script>/)![1]
    const bridge = new Function('window', `${js}\nreturn window.uchrom`)(frame)
    const states: unknown[] = []
    const unsubscribe = bridge.onState((state: unknown) => states.push(state))
    const data = { source: 'uchrom-host', type: 'state', payload: { threshold: 2 } }
    receive({ source: {}, data })
    expect(bridge.getState()).toEqual({ threshold: 1 })
    receive({ source: parent, data })
    unsubscribe()
    receive({ source: parent, data: { ...data, payload: { threshold: 3 } } })
    expect(states).toEqual([{ threshold: 2 }])
    expect(bridge.getState()).toEqual({ threshold: 3 })
    bridge.setState({ threshold: 4 })
    bridge.emit('review.ready', { score: 2 })
    expect(messages).toEqual([
      { source: 'uchrom-sandbox', type: 'set_state', payload: { threshold: 4 } },
      { source: 'uchrom-sandbox', type: 'emit', payload: { name: 'review.ready', payload: { score: 2 } } },
    ])
  })

  it.each(['__proto__', 'constructor', 'prototype'])('rejects nested unsafe keys (%s)', (key) => {
    const data = JSON.parse(`{"nested":[{"${key}":{}}]}`)
    expect(() => assertSafeKeys(data)).toThrow(/unsafe/)
    expect(() => parseCustomSpec({ kind: 'workbench', initialState: data })).toThrow(/unsafe/)
  })

  it('parses a workbench, normalizes an embedded plot, and combines defaults and initial state', () => {
    const spec = parseCustomSpec({
      kind: 'workbench',
      metrics: [{ label: 'Cells', value: 2 }],
      controls: [
        { key: 'threshold', label: 'Threshold', kind: 'slider', min: 0, max: 1, default: 0.2 },
        { key: 'include', label: 'Include', kind: 'boolean', default: true },
        { key: 'type', label: 'Type', kind: 'select', options: [{ label: 'Any', value: '' }] },
      ],
      initialState: { threshold: 0.5 },
      plot: { mark: 'point', data: { values: [] } },
      candidates: [{ id: 'candidate', label: 'Candidate', cell_id: 'c1' }],
      actions: [{ id: 'review', label: 'Review', variant: 'primary' }],
    })
    if (spec.kind !== 'workbench') throw new Error('expected workbench')
    expect(spec.plot?.kind).toBe('vega-lite')
    expect(extractWorkbenchInitialState(spec)).toEqual({ threshold: 0.5, include: true, type: '' })
    expect(() => parseCustomSpec({ kind: 'workbench', plot: { mark: 'point', data: { url: 'https://example.com/data' } } })).toThrow(/blocked/)
  })

  it.each([['metrics', 12], ['controls', 24], ['candidates', 500], ['actions', 12]])('enforces the %s limit of %d', (key, limit) => {
    expect(() => parseCustomSpec({ kind: 'workbench', [key]: Array(limit + 1).fill({}) })).toThrow(new RegExp(String(limit)))
  })

  it.each([
    { kind: 'slider', min: 5, max: 3 },
    { kind: 'number', min: '0', max: 1 },
    { kind: 'number', min: -Infinity, max: 1 },
    { kind: 'boolean', default: 'false' },
    { kind: 'select', options: [] },
    { kind: 'select', options: [{ label: 'One', value: 1 }] },
  ])('rejects invalid controls (%j)', (control) => {
    expect(() => parseCustomSpec({ kind: 'workbench', controls: [{ ...control, key: 'test', label: 'Test' }] })).toThrow()
  })

  it('validates initialState types/ranges and sanitizes control signal keys', () => {
    expect(sanitizeWorkbenchSignalKey('qc-threshold')).toBe('qc_threshold')
    expect(() => parseCustomSpec({
      kind: 'workbench',
      controls: [{ key: 'qc_cut', label: 'QC', kind: 'slider', min: 0, max: 1, default: 0.5 }],
      initialState: { qc_cut: 'bad' },
    })).toThrow(/finite number/)
    expect(() => parseCustomSpec({
      kind: 'workbench',
      controls: [
        { key: 'qc-cut', label: 'A', kind: 'boolean' },
        { key: 'qc_cut', label: 'B', kind: 'boolean' },
      ],
    })).toThrow(/duplicate sanitized/)
    expect(() => parseCustomSpec({
      kind: 'workbench',
      controls: [{ key: 'qc-cut', label: 'A', kind: 'slider', min: 0, max: 1, default: 0.2 }],
      initialState: { qc_cut: 0.9 },
    })).toThrow(/conflicting sanitized/)
  })
})

describe('lazy Vega-Lite runtime compilation and headless SVG rendering', () => {
  it('compiles volcano plot with sanitized workbench param names and prefers control key over colliding key', () => {
    const spec = parseCustomSpec({
      kind: 'vega-lite',
      data: { values: [{ x: 1, y: 2 }] },
      mark: 'point',
      encoding: { x: { field: 'x', type: 'quantitative' }, y: { field: 'y', type: 'quantitative' } },
    })
    if (spec.kind !== 'vega-lite') throw new Error('unexpected')
    const compiled = compileVegaLiteSpec(spec, {
      width: 300,
      height: 200,
      palette: DARK,
      selectedCells: [],
      locus: null,
      syncLocus: false,
      syncSelection: false,
      workbenchParams: { 'qc-threshold': 0.5, qc_threshold: 0.9 },
      workbenchControlKeys: ['qc-threshold'],
    })
    const sig = (compiled.vgSpec.signals ?? []).find((entry) => entry.name === 'workbench_qc_threshold') as
      | { name: string; value?: unknown }
      | undefined
    expect(sig?.value).toBe(0.5)
  })
  it('compiles volcano plot with theme, locus axis, selection signal, and emits real vector SVG', async () => {
    const spec = parseCustomSpec({
      kind: 'vega-lite',
      title: 'Volcano',
      bindings: { cellField: 'cell_id', locusAxis: 'x' },
      data: {
        values: [
          { cell_id: 'c1', x: 1500, y: 2.3, sig: 'up' },
          { cell_id: 'c2', x: 2500, y: 0.4, sig: 'ns' },
        ],
      },
      mark: 'point',
      encoding: {
        x: { field: 'x', type: 'quantitative' },
        y: { field: 'y', type: 'quantitative' },
        color: { field: 'sig', type: 'nominal' },
      },
    })
    if (spec.kind !== 'vega-lite') throw new Error('unexpected')
    const lightPalette: Palette = { ...DARK, name: 'light', viewportBg: '#ffffff', text: '#1f2328', strong: '#111111' }
    const compiled = compileVegaLiteSpec(spec, {
      width: 400,
      height: 300,
      palette: DARK,
      selectedCells: ['c1'],
      locus: { chrom: 'chr1', start: 1000, end: 3000 },
      syncLocus: true,
      syncSelection: true,
    })
    expect(compiled.renderer).toBe('svg')
    expect(compiled.hasBrushParam).toBe(true)

    const svg = await renderVegaLiteToSvgString(spec, {
      width: 400,
      height: 300,
      palette: lightPalette,
      selectedCells: ['c1'],
    })
    expect(svg).toContain('<svg')
    expect(svg).toContain('<path')
    expect(svg).toContain('<text')
  })
})


describe('dataset and pane scoped custom state', () => {
  const dataset = { id: 'd1', name: 'Sample', path: '/sample', n_spots: 0, n_traces: 0, n_cells: 0, xyz_unit: null, trace_mode: false, chroms: [] }
  beforeEach(() => {
    useStore.setState({
      datasets: [dataset], activeDatasetId: dataset.id, workspace: workspaceOf(['3d']),
      workspaceOwner: dataset.name, savedWorkspaces: {}, customSpecs: {}, customState: {},
    })
  })

  it('seeds and merges state via open_view, update_view, and the state actions', async () => {
    const spec = { kind: 'workbench', controls: [{ key: 'gate', label: 'Gate', kind: 'boolean', default: true }] }
    const { pane } = await runAction('open_view', { type: 'custom', spec, custom_state: { gate: false, scope: 'all' } }) as { pane: string }
    expect(await runAction('get_custom_state')).toEqual({ dataset_id: dataset.id, pane, state: { gate: false, scope: 'all' } })
    await runAction('update_view', { pane, spec: { ...spec, initialState: { limit: 3 } }, custom_state: { scope: 'selected' } })
    expect(await runAction('get_custom_state')).toMatchObject({ state: { gate: false, limit: 3, scope: 'selected' } })
    await runAction('set_custom_state', { state: { limit: 4 } })
    expect(await runAction('get_custom_state')).toMatchObject({ state: { gate: false, limit: 4 } })
    expect(await runAction('set_custom_state', { pane, state: { gate: true }, replace: true })).toEqual({ dataset_id: dataset.id, pane, state: { gate: true } })
    useStore.getState().setCustomState('closed', { stale: true })
    useStore.getState().setCustomState(pane, { other: true }, { datasetId: 'd2' })
    expect(getWorkspaceSnapshot()?.custom_state).toEqual({ [pane]: { gate: true } })
  })

  it('validates UTF-8 bytes and the merged state before writing', () => {
    const s = useStore.getState()
    s.setCustomState('P1', { a: 'é'.repeat(16_384) })
    expect(() => s.setCustomState('P1', { b: 'é'.repeat(16_384) })).toThrow(/65536/)
    expect(() => s.setCustomState('P1', { values: [Infinity] })).toThrow(/finite/)
    expect(() => s.setCustomState('P1', JSON.parse('{"a":{"constructor":{}}}'))).toThrow(/unsafe/)
    expect(Object.keys(useStore.getState().customState[dataset.id].P1)).toEqual(['a'])
  })

  it('clears state and spec across setWorkspace, resetWorkspace, and dataset switches', async () => {
    const d2 = { ...dataset, id: 'd2', name: 'Other' }
    useStore.setState({ datasets: [dataset, d2] })
    const specA = { kind: 'workbench', title: 'Spec A', initialState: { gate: true } }
    const specB = { kind: 'workbench', title: 'Spec B', initialState: { gate: false } }
    const { pane } = await runAction('open_view', { type: 'custom', spec: specA }) as { pane: string }
    useStore.getState().setActiveDataset('d2')
    useStore.getState().setWorkspace(() => workspaceOf(['3d']))
    await runAction('open_view', { type: 'custom', spec: specB })
    useStore.getState().setActiveDataset(dataset.id)
    expect(useStore.getState().customSpecs[customSpecKey(dataset.id, pane)]).toMatchObject({ title: 'Spec A' })
    expect(useStore.getState().customSpecs[customSpecKey('d2', pane)]).toMatchObject({ title: 'Spec B' })

    const s = useStore.getState()
    s.setCustomState(pane, { otherDataset: true }, { datasetId: 'd2' })
    s.setWorkspace((workspace) => removePane(workspace, pane))
    expect(useStore.getState().customSpecs[customSpecKey(dataset.id, pane)]).toBeUndefined()
    expect(useStore.getState().customState[dataset.id]?.[pane]).toBeUndefined()
    expect(useStore.getState().customState.d2[pane]).toEqual({ gate: false, otherDataset: true })
    expect(await runAction('open_view', { type: 'custom', spec: { kind: 'sandbox_html', html: '<div />' } })).toEqual({ pane })
    useStore.getState().resetWorkspace(true)
    expect(useStore.getState().customSpecs[customSpecKey(dataset.id, pane)]).toBeUndefined()
    expect(useStore.getState().customState[dataset.id]?.[pane]).toBeUndefined()
    expect(useStore.getState().customSpecs[customSpecKey('d2', pane)]).toMatchObject({ title: 'Spec B' })
    useStore.getState().removeDataset('d2')
    expect(useStore.getState().customSpecs[customSpecKey('d2', pane)]).toBeUndefined()
    expect(useStore.getState().customState.d2).toBeUndefined()

    const { pane: artPane } = await runAction('open_view', { type: 'custom', artifact_id: 'art_1' }) as { pane: string }
    useStore.getState().setCustomSpec('art_1', { kind: 'sandbox_html', html: '<p>art</p>' }, dataset.id)
    expect(useStore.getState().workspace.panes.find((p) => p.id === artPane)?.customSpecDatasetId).toBe(dataset.id)
    useStore.getState().setWorkspace((workspace) => removePane(workspace, artPane))
    expect(useStore.getState().customSpecs[customSpecKey(dataset.id, 'art_1')]).toBeUndefined()

    const ovKey = fieldKey(dataset.id, 'ov_score')
    const beforeEpoch = getFieldLoadEpoch(ovKey)
    useStore.getState().refreshDataset({
      ...dataset,
      overlay_revision: 1,
      cell_fields: [{ name: 'ov_score', group: 'cell', label: 'ov_score', kind: 'numeric', overlay: true, min: 0, max: 1, n_valid: 1 }],
    })
    expect(getFieldLoadEpoch(ovKey)).toBeGreaterThan(beforeEpoch)
    // Pure getFieldLoadEpoch reads across >3000 keys must not advance unbumped epochs;
    // removing an unbumped overlay field in refreshDataset and removing the dataset must advance its epoch.
    const uncachedKey = fieldKey(dataset.id, 'removed_ov')
    const steadyKey = fieldKey(dataset.id, 'steady_field')
    const steady0 = getFieldLoadEpoch(steadyKey)
    for (let i = 0; i < 3050; i++) getFieldLoadEpoch(fieldKey(dataset.id, `other_${i}`))
    expect(getFieldLoadEpoch(steadyKey)).toBe(steady0)

    useStore.getState().refreshDataset({
      ...dataset,
      overlay_revision: 2,
      cell_fields: [{ name: 'removed_ov', group: 'cell', label: 'removed_ov', kind: 'numeric', overlay: true, min: 0, max: 1, n_valid: 1 }],
    })
    const ovStart = getFieldLoadEpoch(uncachedKey)
    useStore.getState().refreshDataset({ ...dataset, overlay_revision: 3, cell_fields: [] })
    const e1 = getFieldLoadEpoch(uncachedKey)
    expect(e1).toBeGreaterThan(ovStart)
    // Cascade >2000 bumps across >256 datasets keeps monotonic bounds without growing unboundedly.
    for (let i = 0; i < 2100; i++) bumpFieldLoadEpoch(fieldKey(`bulk_${i % 270}`, `f_${i}`))
    useStore.getState().removeDataset(dataset.id)
    expect(getFieldLoadEpoch(uncachedKey)).toBeGreaterThan(e1)

    const roundTrip = parseWorkspaces({
      Sample: { ...workspaceOf(['3d']), panes: [{ id: 'P2', type: 'custom', embeddingKey: null, dims: [0, 1], customSpecDatasetId: 'd1', customSpec: { kind: 'sandbox_html', html: '<p />' } }] },
    })
    expect(roundTrip.Sample.panes[0].customSpecDatasetId).toBe('d1')
  })

  it('rejects stale deferred field responses for removed or unseen overlays', async () => {
    const queue: Array<(v: { field: string; kind: 'numeric'; cell_ids: string[]; values: number[] }) => void> = []
    const spy = vi.spyOn(api, 'fetchCellValues').mockImplementation(
      () => new Promise((resolve) => { queue.push(resolve) }),
    )
    const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0))
    try {
      // Unseen field (cell_fields explicitly lists [] without 'ov_unseen'): loadFieldValues ignores it cleanly.
      useStore.getState().refreshDataset({ ...dataset, id: 'd_unseen', overlay_revision: 0, cell_fields: [] })
      loadFieldValues('d_unseen', 'ov_unseen')
      expect(queue).toHaveLength(0)

      // Known overlay removed while initial fetch is in-flight: stale response is discarded and not retried.
      useStore.getState().refreshDataset({
        ...dataset,
        id: 'd_known',
        overlay_revision: 1,
        cell_fields: [{ name: 'ov_score', group: 'cell', label: 'ov_score', kind: 'numeric', overlay: true, min: 0, max: 1, n_valid: 1 }],
      })
      loadFieldValues('d_known', 'ov_score')
      expect(queue).toHaveLength(1)
      useStore.getState().refreshDataset({ ...dataset, id: 'd_known', overlay_revision: 2, cell_fields: [] })
      queue.shift()!({ field: 'ov_score', kind: 'numeric', cell_ids: ['c1'], values: [42] })
      await flush()
      expect(useStore.getState().cellValues[fieldKey('d_known', 'ov_score')]).toBeUndefined()
      expect(queue).toHaveLength(0)

      // Unsummarized dataset (cell_fields undefined) starts fetch, then refreshDataset with cell_fields=[] invalidates it.
      useStore.getState().refreshDataset({ ...dataset, id: 'd_nosum', overlay_revision: 0, cell_fields: undefined })
      loadFieldValues('d_nosum', 'ov_late')
      expect(queue).toHaveLength(1)
      useStore.getState().refreshDataset({ ...dataset, id: 'd_nosum', overlay_revision: 1, cell_fields: [] })
      queue.shift()!({ field: 'ov_late', kind: 'numeric', cell_ids: ['c1'], values: [99] })
      await flush()
      expect(useStore.getState().cellValues[fieldKey('d_nosum', 'ov_late')]).toBeUndefined()
      expect(queue).toHaveLength(0)

      // Out-of-order delayed refresh with lower overlay_revision cannot roll back removal summary or trigger fetches.
      useStore.getState().refreshDataset({
        ...dataset,
        id: 'd_known',
        overlay_revision: 1,
        cell_fields: [{ name: 'ov_score', group: 'cell', label: 'ov_score', kind: 'numeric', overlay: true, min: 0, max: 1, n_valid: 1 }],
      })
      const current = useStore.getState().datasets.find((d) => d.id === 'd_known')!
      expect(current.overlay_revision).toBe(2)
      expect(current.cell_fields).toEqual([])
      loadFieldValues('d_known', 'ov_score')
      expect(queue).toHaveLength(0)
    } finally {
      spy.mockRestore()
    }
  })
})

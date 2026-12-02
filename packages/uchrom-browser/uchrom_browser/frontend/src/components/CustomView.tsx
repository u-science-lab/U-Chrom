import { useEffect, useMemo, useRef, useState } from 'react'
import { runAction } from '../actions'
import { fetchArtifact } from '../api'
import { registerAsyncVectorHook } from '../capture'
import { CONTROLPAGE_ID } from '../control'
import { assertJsonSize, assertSafeKeys, buildSandboxSrcDoc, extractWorkbenchInitialState, parseCustomSpec, type CompareMode, type CustomViewSpec, type ImageCompareCustomSpec, type SandboxHtmlCustomSpec, type VegaLiteCustomSpec, type WorkbenchAction, type WorkbenchCandidate, type WorkbenchControl, type WorkbenchCustomSpec } from '../customSpec'
import { EMPTY_ANNOTATIONS, activeView, customSpecKey, fieldKey, useStore } from '../store'
import { useLocus } from '../useLocus'
import { useTheme } from '../useTheme'
import { loadFieldValues } from '../useOmicsLoader'
import { triageTargetLocus } from '../triage'
import { updatePane, type Pane } from '../workspace'
import type { CellValue } from '../types'
import type { MountedVegaView } from '../vegaRuntime'
import { Select } from './Select'

import { useSize } from './useSize'

const EMPTY_CUSTOM_STATE: Record<string, unknown> = {}
const MAX_UI_EVENT_BYTES = 32 * 1024

function useResolvedSpec(pane: Pane): { spec: CustomViewSpec | null; error: string | null; loading: boolean } {
  const dsId = useStore((s) => s.activeDatasetId)
  const wrongOwner = !!(pane.customSpecDatasetId && dsId && pane.customSpecDatasetId !== dsId)
  const stored = useStore((s) => (!wrongOwner && dsId ? s.customSpecs[customSpecKey(dsId, pane.artifactId ?? pane.id)] : undefined) ?? null)
  const setCustomSpec = useStore((s) => s.setCustomSpec)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    if (wrongOwner || stored || !pane.artifactId || !dsId) return
    let live = true
    setLoading(true)
    fetchArtifact(dsId, pane.artifactId)
      .then((art) => {
        if (!live) return
        const parsed = parseCustomSpec(art.spec)
        setCustomSpec(pane.artifactId!, parsed, dsId)
        setError(null)
      })
      .catch((e: Error) => live && setError(e.message))
      .finally(() => live && setLoading(false))
    return () => {
      live = false
    }
  }, [wrongOwner, stored, pane.artifactId, dsId, setCustomSpec])

  const inline = useMemo(() => {
    if (wrongOwner) return { spec: null, err: null as string | null }
    if (stored) return { spec: stored, err: null as string | null }
    if (!pane.customSpec) return { spec: null, err: null as string | null }
    try {
      return { spec: parseCustomSpec(pane.customSpec), err: null as string | null }
    } catch (e) {
      return { spec: null, err: e instanceof Error ? e.message : String(e) }
    }
  }, [wrongOwner, stored, pane.customSpec])

  return { spec: inline.spec, error: error ?? inline.err, loading }
}

export function CustomControls({ pane }: { pane: Pane }) {
  const setWorkspace = useStore((s) => s.setWorkspace)
  const { spec } = useResolvedSpec(pane)
  const upd = (patch: Partial<Pane>) => setWorkspace((w) => updatePane(w, pane.id, patch))
  const mode = pane.compareMode ?? (spec?.kind === 'image_compare' ? (spec.mode ?? (spec.secondary ? 'swipe' : 'single')) : 'single')
  return (
    <div className="custom-controls">
      {spec?.kind === 'image_compare' && (
        <>
          <label className="insp-text small">
            compare
            <Select value={mode} onChange={(e) => upd({ compareMode: e.target.value as CompareMode })}>
              <option value="single">single</option>
              {spec.secondary && <option value="split">split</option>}
              {spec.secondary && <option value="swipe">swipe</option>}
              {spec.secondary && <option value="blend">blend</option>}
            </Select>
          </label>
          {spec.secondary && mode === 'swipe' && (
            <label className="insp-text small">
              swipe
              <input
                type="range"
                min={0}
                max={1}
                step={0.02}
                value={pane.swipe ?? spec.swipe ?? 0.5}
                onChange={(e) => upd({ swipe: Number(e.target.value) })}
              />
            </label>
          )}
          {spec.secondary && mode === 'blend' && (
            <label className="insp-text small">
              opacity
              <input
                type="range"
                min={0}
                max={1}
                step={0.02}
                value={pane.blendOpacity ?? spec.opacity ?? 0.5}
                onChange={(e) => upd({ blendOpacity: Number(e.target.value) })}
              />
            </label>
          )}
        </>
      )}
      <label className="check small">
        <input type="checkbox" checked={pane.syncSelection !== false} onChange={(e) => upd({ syncSelection: e.target.checked })} /> sync selection
      </label>
      <label className="check small">
        <input type="checkbox" checked={pane.syncLocus !== false} onChange={(e) => upd({ syncLocus: e.target.checked })} /> sync locus
      </label>
    </div>
  )
}

export function CustomView({ pane }: { pane: Pane }) {
  const { spec, error, loading } = useResolvedSpec(pane)
  const title = pane.customTitle ?? spec?.title ?? null
  return (
    <div className="custom-view">
      {title && spec?.kind !== 'workbench' && <div className="custom-title muted small">{title}</div>}
      {loading && <div className="muted pane-empty">Loading custom view…</div>}
      {error && <div className="error pane-error">{error}</div>}
      {!loading && !error && !spec && (
        <div className="muted pane-empty">Custom view — push a Vega-Lite chart, image comparison, sandbox HTML, or workbench via agent or Python (`ws.open_custom_view(...)`).</div>
      )}
      {spec?.kind === 'vega-lite' && <VegaLitePane pane={pane} spec={spec} />}
      {spec?.kind === 'image_compare' && <ImageComparePane pane={pane} spec={spec} />}
      {spec?.kind === 'sandbox_html' && <SandboxHtmlPane pane={pane} spec={spec} />}
      {spec?.kind === 'workbench' && <WorkbenchPane pane={pane} spec={spec} />}
    </div>
  )
}

function VegaLitePane({ pane, spec, workbenchState, workbenchControlKeys }: {
  pane: Pane
  spec: VegaLiteCustomSpec
  workbenchState?: Record<string, unknown>
  workbenchControlKeys?: string[]
}) {
  const hostRef = useRef<HTMLDivElement>(null)
  const mountRef = useRef<HTMLDivElement>(null)
  const vegaRef = useRef<MountedVegaView | null>(null)
  const workbenchStateRef = useRef(workbenchState)
  workbenchStateRef.current = workbenchState
  const size = useSize(hostRef)
  const pal = useTheme()
  const { locus } = useLocus()
  const selectionCells = useStore((s) => activeView(s).selection?.cells ?? null)
  const focusCell = useStore((s) => activeView(s).focusCell)
  const selectedCells = useMemo(
    () => (selectionCells && selectionCells.length ? selectionCells : focusCell ? [focusCell] : []),
    [selectionCells, focusCell],
  )
  const [renderErr, setRenderErr] = useState<string | null>(null)
  const syncLocus = pane.syncLocus !== false
  const syncSelection = pane.syncSelection !== false

  const specJson = useMemo(() => JSON.stringify(spec), [spec])
  const locusKey = syncLocus && spec.bindings?.locusAxis && locus ? `${locus.chrom}:${locus.start}-${locus.end}` : ''

  useEffect(() => {
    const mountEl = mountRef.current
    if (!mountEl || size.w < 40 || size.h < 40) return
    let live = true
    let mounted: MountedVegaView | null = null
    setRenderErr(null)

    import('../vegaRuntime')
      .then(async ({ mountVegaLite }) => {
        if (!live) return
        mounted = await mountVegaLite(mountEl, spec, {
          width: size.w,
          height: size.h,
          palette: pal,
          selectedCells: useStore.getState().views[useStore.getState().activeDatasetId ?? '']?.selection?.cells ??
            (useStore.getState().views[useStore.getState().activeDatasetId ?? '']?.focusCell
              ? [useStore.getState().views[useStore.getState().activeDatasetId ?? '']!.focusCell!]
              : []),
          locus,
          syncLocus,
          syncSelection,
          workbenchParams: workbenchStateRef.current,
          workbenchControlKeys,
          onFocusCell: (cell) => {
            if (syncSelection) useStore.getState().focusCell(cell)
          },
          onSelectCells: (cells) => {
            if (syncSelection && cells.length) void runAction('select_cells', { cells }).catch(() => undefined)
          },
          onSetLocus: (next) => {
            if (syncLocus) void runAction('set_locus', next).catch(() => undefined)
          },
        })
        if (!live) {
          mounted.destroy()
          return
        }
        vegaRef.current = mounted
        if (workbenchStateRef.current) mounted.updateWorkbenchParams(workbenchStateRef.current)
        // Ensure SVG/PDF capture gets vector output even when >5000 points switched Vega to Canvas.
        const canvas = mountEl.querySelector('canvas')
        if (canvas) {
          registerAsyncVectorHook(pane.id, {
            canvas,
            buildSvg: () => mounted!.toSVG(),
          })
        }
      })
      .catch((e: Error) => {
        if (live) setRenderErr(e.message)
      })

    return () => {
      live = false
      registerAsyncVectorHook(pane.id, null)
      const cur = vegaRef.current ?? mounted
      vegaRef.current = null
      cur?.destroy()
      mountEl.innerHTML = ''
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pane.id, specJson, size.w, size.h, pal, syncLocus, syncSelection, locusKey])

  // Fast signal-only highlight update when global selection changes (within 1 frame).
  const selKey = selectedCells.join('\u0000')
  useEffect(() => {
    vegaRef.current?.updateSelectedCells(selectedCells)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selKey, syncSelection])

  useEffect(() => {
    if (workbenchState) vegaRef.current?.updateWorkbenchParams(workbenchState)
  }, [workbenchState])

  return (
    <div ref={hostRef} className="custom-vega-host">
      {renderErr && <div className="error pane-error">{renderErr}</div>}
      <div ref={mountRef} className="custom-vega-mount" />
    </div>
  )
}

function ImageComparePane({ pane, spec }: { pane: Pane; spec: ImageCompareCustomSpec }) {
  const setWorkspace = useStore((s) => s.setWorkspace)
  const { locus } = useLocus()
  const mode: CompareMode = pane.compareMode ?? spec.mode ?? (spec.secondary ? 'swipe' : 'single')
  const swipe = pane.swipe ?? spec.swipe ?? 0.5
  const opacity = pane.blendOpacity ?? spec.opacity ?? 0.5

  const renderSide = (side: ImageCompareCustomSpec['primary'], key: string, style?: React.CSSProperties) => (
    <div className="compare-layer" key={key} style={style}>
      {side.svg ? (
        <div className="compare-svg" dangerouslySetInnerHTML={{ __html: side.svg }} />
      ) : (
        <img src={side.src} alt={side.label ?? key} draggable={false} />
      )}
      {side.label && <span className="compare-label small">{side.label}</span>}
    </div>
  )

  const locusTransform = useMemo<React.CSSProperties>(() => {
    if (pane.syncLocus === false || !spec.locusBounds || !locus || locus.chrom !== spec.locusBounds.chrom) return {}
    const fullSpan = spec.locusBounds.end - spec.locusBounds.start
    const viewSpan = locus.end - locus.start
    if (!(fullSpan > 0 && viewSpan > 0)) return {}
    const scale = Math.max(0.2, Math.min(20, fullSpan / viewSpan))
    const offsetPct = ((spec.locusBounds.start - locus.start) / viewSpan) * 100
    return scale !== 1 || offsetPct !== 0
      ? { transform: `translateX(${offsetPct.toFixed(2)}%) scaleX(${scale.toFixed(4)})`, transformOrigin: 'left center' }
      : {}
  }, [pane.syncLocus, spec.locusBounds, locus])

  if (mode === 'split' && spec.secondary) {
    return (
      <div className="compare-split" style={locusTransform}>
        <div className="compare-cell">{renderSide(spec.primary, 'primary')}</div>
        <div className="compare-cell">{renderSide(spec.secondary, 'secondary')}</div>
      </div>
    )
  }

  return (
    <div className="compare-stage" style={locusTransform}>
      {renderSide(spec.primary, 'primary')}
      {spec.secondary && mode === 'swipe' && renderSide(spec.secondary, 'secondary', { clipPath: `inset(0 0 0 ${Math.round(swipe * 100)}%)` })}
      {spec.secondary && mode === 'blend' && renderSide(spec.secondary, 'secondary', { opacity })}
      {spec.secondary && mode === 'swipe' && (
        <div className="compare-divider" data-capture="skip" style={{ left: `${swipe * 100}%` }}>
          <input
            aria-label="Swipe comparison"
            className="compare-swipe-input"
            type="range"
            min={0}
            max={1}
            step={0.01}
            value={swipe}
            onChange={(e) => setWorkspace((w) => updatePane(w, pane.id, { swipe: Number(e.target.value) }))}
          />
        </div>
      )}
    </div>
  )
}

function usePaneCustomState(datasetId: string | null, paneId: string) {
  return useStore((s) => datasetId ? s.customState[datasetId]?.[paneId] : undefined)
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function matchesSandboxTarget(value: Record<string, unknown>, datasetId: string, paneId: string): boolean {
  return (value.datasetId === undefined || value.datasetId === datasetId) &&
    (value.dataset_id === undefined || value.dataset_id === datasetId) &&
    (value.paneId === undefined || value.paneId === paneId) &&
    (value.pane === undefined || value.pane === paneId) &&
    (value.page === undefined || value.page === CONTROLPAGE_ID)
}

async function postUiEvent(pane: string, datasetId: string, event: {
  name: string
  payload: unknown
  action_id?: string
  label?: string
}): Promise<void> {
  const state = useStore.getState()
  if (state.activeDatasetId !== datasetId || !state.workspace.panes.some((item) => item.id === pane)) return
  assertJsonSize(event.payload, MAX_UI_EVENT_BYTES, 'event payload')
  const response = await fetch('/api/control/ui-events', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      ...event,
      page: CONTROLPAGE_ID,
      pane,
      dataset_id: datasetId,
      custom_state: state.customState[datasetId]?.[pane] ?? EMPTY_CUSTOM_STATE,
    }),
  })
  if (!response.ok) throw new Error(`Action could not be sent (HTTP ${response.status})`)
}

function SandboxHtmlPane({ pane, spec }: { pane: Pane; spec: SandboxHtmlCustomSpec }) {
  const iframeRef = useRef<HTMLIFrameElement>(null)
  const pal = useTheme()
  const { locus } = useLocus()
  const dsId = useStore((s) => s.activeDatasetId)
  const view = useStore(activeView)
  const syncLocus = pane.syncLocus !== false
  const syncSelection = pane.syncSelection !== false
  const paneCustomState = usePaneCustomState(dsId, pane.id) ?? EMPTY_CUSTOM_STATE
  const annotations = useStore((s) => (dsId ? s.annotations[dsId] : undefined) ?? EMPTY_ANNOTATIONS)

  const snapshotPayload = useMemo(() => ({
    datasetId: dsId,
    paneId: pane.id,
    focusCell: view.focusCell,
    focusGroup: view.focusGroup,
    selection: view.selection,
    locus,
    customState: paneCustomState,
    annotations,
    theme: pal,
  }), [dsId, pane.id, paneCustomState, annotations, view.focusCell, view.focusGroup, view.selection, locus, pal])

  const srcDoc = useMemo(() => buildSandboxSrcDoc(spec.html, snapshotPayload), [spec.html, dsId, pane.id]) // eslint-disable-line react-hooks/exhaustive-deps
  const sendSnapshot = () => iframeRef.current?.contentWindow?.postMessage({ source: 'uchrom-host', type: 'state', payload: snapshotPayload }, '*')
  useEffect(sendSnapshot, [snapshotPayload])

  useEffect(() => {
    const onMessage = (ev: MessageEvent) => {
      const frame = iframeRef.current?.contentWindow
      if (!frame || ev.source !== frame || !dsId) return
      const s = useStore.getState()
      if (s.activeDatasetId !== dsId || !s.workspace.panes.some((item) => item.id === pane.id && item.type === 'custom')) return
      const msg: unknown = ev.data
      if (!isRecord(msg) || msg.source !== 'uchrom-sandbox' || !isRecord(msg.payload)) return
      try {
        assertSafeKeys(msg)
        const payload = msg.payload
        if (!matchesSandboxTarget(msg, dsId, pane.id) || !matchesSandboxTarget(payload, dsId, pane.id)) return
        if (msg.type === 'set_state') {
          s.setCustomState(pane.id, payload, { datasetId: dsId })
          return
        }
        if (msg.type === 'emit') {
          assertJsonSize(payload, MAX_UI_EVENT_BYTES, 'event payload')
          const { name, payload: data = null } = payload
          if (typeof name !== 'string' || !/^[a-zA-Z0-9_.-]{1,64}$/.test(name)) return
          if (isRecord(data) && !matchesSandboxTarget(data, dsId, pane.id)) return
          void postUiEvent(pane.id, dsId, { name, payload: data }).catch((err: unknown) => {
            useStore.getState().setError(err instanceof Error ? err.message : String(err))
          })
          return
        }
        assertJsonSize(payload)
        if (msg.type === 'select_cells' && syncSelection) {
          const { cells, name } = payload
          if (!Array.isArray(cells) || !cells.length || !cells.every((cell) => typeof cell === 'string' && cell)) return
          if (name != null && typeof name !== 'string') return
          void runAction('select_cells', { cells, name, dataset_id: dsId }).catch(() => undefined)
        } else if (msg.type === 'focus' && syncSelection) {
          const { cell, group } = payload
          if ((cell != null && typeof cell !== 'string') || (group != null && typeof group !== 'string')) return
          void runAction('focus', { cell, group }).catch(() => undefined)
        } else if (msg.type === 'set_locus' && syncLocus) {
          const { chrom, start, end } = payload
          if (typeof chrom !== 'string' || (start != null && typeof start !== 'number') || (end != null && typeof end !== 'number')) return
          void runAction('set_locus', { chrom, start, end }).catch(() => undefined)
        } else if (msg.type === 'annotate') {
          s.addAnnotation(dsId, payload)
        }
      } catch {
        // Ignore invalid sandbox commands.
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [dsId, pane.id, syncLocus, syncSelection])

  return (
    <iframe
      ref={iframeRef}
      className="custom-sandbox-frame"
      sandbox="allow-scripts"
      referrerPolicy="no-referrer"
      title={pane.customTitle ?? spec.title ?? 'Custom sandbox view'}
      srcDoc={srcDoc}
      onLoad={sendSnapshot}
    />
  )
}

function formatWorkbenchValue(value: unknown): string {
  if (typeof value === 'boolean') return value ? 'On' : 'Off'
  if (value == null) return '—'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function previewMatches(control: WorkbenchControl, threshold: unknown, values: Map<string, CellValue> | undefined): number | null {
  if (!values) return null
  const op = control.previewOp ?? '=='
  let count = 0
  for (const value of values.values()) {
    if (value == null) continue
    if (op === '==') count += Number(value === threshold)
    else if (typeof value === 'number' && typeof threshold === 'number') count += Number(op === '>=' ? value >= threshold : value <= threshold)
  }
  return count
}

function WorkbenchControlRow({ control, value, dsId, update }: {
  control: WorkbenchControl
  value: unknown
  dsId: string
  update(value: string | boolean | number): void
}) {
  const { previewField, label } = control
  const field = useStore((s) => previewField ? s.cellValues[fieldKey(dsId, previewField)] : undefined)
  const knownField = useStore((s) => {
    if (!previewField) return false
    const ds = s.datasets.find((dataset) => dataset.id === dsId)
    return ds ? (ds.cell_fields === undefined || ds.cell_fields.some((f) => f.name === previewField)) : false
  })
  const revision = useStore((s) => s.datasets.find((dataset) => dataset.id === dsId)?.overlay_revision)
  const hasField = field !== undefined
  useEffect(() => {
    if (previewField && knownField) loadFieldValues(dsId, previewField)
  }, [dsId, previewField, knownField, revision, hasField])
  const count = useMemo(() => previewMatches(control, value, field), [control, value, field])
  const display = control.kind === 'select' ? control.options.find((option) => option.value === value)?.label : undefined
  const common = { 'data-capture': 'skip', 'aria-label': label }
  return (
    <div className="workbench-control">
      <div className="workbench-control-summary">
        <span>{label}</span>
        <span className="workbench-control-value">{display ?? formatWorkbenchValue(value)}</span>
        {previewField && <span className="workbench-preview">{count === null ? '—' : `${count} cells match`}</span>}
      </div>
      {control.kind === 'select' ? (
        <select {...common} value={typeof value === 'string' ? value : ''} onChange={(event) => update(event.target.value)}>
          {control.options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
        </select>
      ) : control.kind === 'boolean' ? (
        <input {...common} type="checkbox" checked={value === true} onChange={(event) => update(event.target.checked)} />
      ) : (
        <input
          {...common}
          type={control.kind === 'slider' ? 'range' : 'number'}
          min={control.min}
          max={control.max}
          step={control.step ?? 'any'}
          value={typeof value === 'number' ? value : ''}
          onChange={(event) => {
            const next = event.target.valueAsNumber
            if (Number.isFinite(next)) update(Math.max(control.min, Math.min(control.max, next)))
          }}
        />
      )}
    </div>
  )
}

function WorkbenchPane({ pane, spec }: { pane: Pane; spec: WorkbenchCustomSpec }) {
  const dsId = useStore((s) => s.activeDatasetId)
  const storedState = usePaneCustomState(dsId, pane.id)
  const initialState = useMemo(() => extractWorkbenchInitialState(spec), [spec])
  const paneCustomState = storedState ?? initialState
  const { chroms, locus, setLocus } = useLocus()
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (dsId && !storedState && useStore.getState().activeDatasetId === dsId &&
      !useStore.getState().customState[dsId]?.[pane.id]) {
      useStore.getState().setCustomState(pane.id, initialState, { datasetId: dsId })
    }
  }, [dsId, pane.id, storedState, initialState])

  if (!dsId) return null
  const title = pane.customTitle ?? spec.title
  const fail = (cause: unknown) => setError(cause instanceof Error ? cause.message : String(cause))
  const update = (key: string, value: unknown) => {
    try {
      useStore.getState().setCustomState(pane.id, { [key]: value }, { datasetId: dsId })
      setError(null)
    } catch (cause) {
      fail(cause)
    }
  }
  const focusCandidate = (candidate: WorkbenchCandidate) => {
    const { metrics: _metrics, ...target } = candidate
    const next = triageTargetLocus(target, chroms)
    if (next) setLocus(next)
    if (candidate.cells?.length) void runAction('select_cells', { dataset_id: dsId, cells: candidate.cells }).catch(fail)
    else if (candidate.cell_id) useStore.getState().focusCell(candidate.cell_id)
  }
  const pinCandidate = ({ id: _id, metrics: _metrics, ...target }: WorkbenchCandidate) => {
    try {
      useStore.getState().addAnnotation(dsId, { ...target, author: 'user' })
      setError(null)
    } catch (cause) {
      fail(cause)
    }
  }
  const postAction = (action: WorkbenchAction) => {
    const view = activeView(useStore.getState())
    setError(null)
    void postUiEvent(pane.id, dsId, {
      name: 'uchrom.ui.action',
      action_id: action.id,
      label: action.label,
      payload: { ...action.payload, locus, selection_count: view.selection?.cells.length ?? (view.focusCell ? 1 : 0) },
    }).catch(fail)
  }
  const metricNames = [...new Set(spec.candidates?.flatMap((candidate) => Object.keys(candidate.metrics ?? {})))]

  return (
    <div className="workbench-pane">
      {(title || spec.subtitle) && (
        <header className="workbench-heading">
          {title && <div className="workbench-title">{title}</div>}
          {spec.subtitle && <div className="workbench-subtitle">{spec.subtitle}</div>}
        </header>
      )}
      {!!spec.metrics?.length && (
        <div className="workbench-metrics">
          {spec.metrics.map((metric, index) => (
            <div className="workbench-metric" key={index}>
              <span className="workbench-metric-label">{metric.label}</span>
              <strong>{formatWorkbenchValue(metric.value)}{metric.unit ? ` ${metric.unit}` : ''}</strong>
              {metric.delta !== undefined && <span className="workbench-metric-delta">{formatWorkbenchValue(metric.delta)}</span>}
              {metric.hint && <span className="workbench-metric-hint">{metric.hint}</span>}
            </div>
          ))}
        </div>
      )}
      {!!spec.controls?.length && (
        <div className="workbench-controls">
          <div className="workbench-section-title">Controls</div>
          {spec.controls.map((control) => (
            <WorkbenchControlRow key={control.key} control={control} value={paneCustomState[control.key]} dsId={dsId}
              update={(value) => update(control.key, value)} />
          ))}
        </div>
      )}
      {spec.plot && (
        <VegaLitePane
          pane={pane}
          spec={spec.plot}
          workbenchState={paneCustomState}
          workbenchControlKeys={spec.controls?.map((control) => control.key)}
        />
      )}
      {!!spec.candidates?.length && (
        <div className="workbench-candidates">
          <div className="workbench-section-title">Candidates</div>
          <div className="workbench-candidate-table">
            <table>
              <thead><tr><th>Candidate</th><th>Target</th>{metricNames.map((name) => <th key={name}>{name}</th>)}<th>Pin</th></tr></thead>
              <tbody>
                {spec.candidates.map((candidate) => (
                  <tr key={candidate.id} tabIndex={0} onClick={() => focusCandidate(candidate)} onKeyDown={(event) => {
                    if (event.target !== event.currentTarget || (event.key !== 'Enter' && event.key !== ' ')) return
                    event.preventDefault()
                    focusCandidate(candidate)
                  }}>
                    <th scope="row">{candidate.label}</th>
                    <td>{candidate.chrom ? `${candidate.chrom}:${candidate.start ?? '?'}–${candidate.end ?? '?'}` : candidate.cell_id ?? candidate.space ?? (candidate.cells?.length ? `${candidate.cells.length} cells` : '—')}</td>
                    {metricNames.map((name) => <td key={name}>{formatWorkbenchValue(candidate.metrics?.[name])}</td>)}
                    <td><button type="button" data-capture="skip" className="btn-xs" title="Pin candidate" aria-label={`Pin ${candidate.label}`} onClick={(event) => {
                      event.stopPropagation()
                      pinCandidate(candidate)
                    }}>📌</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {!!spec.actions?.length && (
        <div className="workbench-actions">
          {spec.actions.map((action) => (
            <button type="button" data-capture="skip" className={action.variant === 'primary' ? 'active' : ''} key={action.id} onClick={() => postAction(action)}>{action.label}</button>
          ))}
        </div>
      )}
      {error && <div role="status" className="error">{error}</div>}
    </div>
  )
}

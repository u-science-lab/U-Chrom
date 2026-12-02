/**
 * Lazy-loaded Vega / Vega-Lite runtime (`import('./vegaRuntime')`).
 * Never imported synchronously by the main bundle so initial page load stays fast.
 */

import * as vega from 'vega'
import * as vegaLite from 'vega-lite'
import { extractDatumBindings, hasBlockedRemoteUrl, sanitizeDataValues, sanitizeWorkbenchSignalKey, type CustomBindings, type VegaLiteCustomSpec } from './customSpec'
import type { Palette } from './theme'

export interface CompiledVegaSpec {
  vgSpec: vega.Spec
  renderer: 'svg' | 'canvas'
  rowCount: number
  rows: Record<string, unknown>[]
  bindings: CustomBindings
  hasBrushParam: boolean
}

type WorkbenchParamValue = string | number | boolean | null

function workbenchEntries(params: Record<string, unknown>, controlKeys?: string[]): [string, WorkbenchParamValue][] {
  const seen = new Map<string, WorkbenchParamValue>()
  const preferred = new Set(controlKeys ?? [])
  const keys = [
    ...(controlKeys ?? []),
    ...Object.keys(params).filter((key) => !preferred.has(key)),
  ]
  for (const key of keys) {
    if (!Object.hasOwn(params, key) || !key.trim()) continue
    const value = params[key]
    const valid =
      value === null || typeof value === 'string' || typeof value === 'boolean' ||
      (typeof value === 'number' && Number.isFinite(value))
    if (!valid) continue
    try {
      const sig = sanitizeWorkbenchSignalKey(key)
      if (!seen.has(sig) || preferred.has(key)) seen.set(sig, value)
    } catch {
      /* skip unsafe keys */
    }
  }
  return [...seen.entries()]
}

function stripCustomKeys(raw: VegaLiteCustomSpec): Record<string, unknown> {
  const inner = raw.spec && typeof raw.spec === 'object' ? { ...raw.spec } : { ...raw }
  delete inner.kind
  delete inner.bindings
  delete inner.spec
  return sanitizeDataValues(inner)
}

function rowCountOf(spec: Record<string, unknown>): { rows: Record<string, unknown>[]; count: number } {
  const d = spec.data as { values?: unknown } | undefined
  if (d && Array.isArray(d.values)) {
    const rows = d.values.filter((r): r is Record<string, unknown> => !!r && typeof r === 'object')
    return { rows, count: rows.length }
  }
  return { rows: [], count: 0 }
}

function isSimpleCartesianScatter(vl: Record<string, unknown>): boolean {
  if (!vl.mark || vl.layer || vl.hconcat || vl.vconcat || vl.facet || vl.repeat) return false
  const m = typeof vl.mark === 'string' ? vl.mark : (vl.mark as { type?: string }).type
  if (m !== 'point' && m !== 'circle' && m !== 'square' && m !== 'tick') return false
  const enc = vl.encoding as Record<string, { type?: string }> | undefined
  return !!(enc?.x && enc?.y && enc.x.type === 'quantitative' && enc.y.type === 'quantitative')
}

export function compileVegaLiteSpec(
  raw: VegaLiteCustomSpec,
  opts: {
    width: number
    height: number
    palette: Palette
    selectedCells?: string[]
    locus?: { chrom: string; start: number; end: number } | null
    syncLocus?: boolean
    syncSelection?: boolean
    interactive?: boolean
    workbenchParams?: Record<string, unknown>
    workbenchControlKeys?: string[]
  },
): CompiledVegaSpec {
  const vl = stripCustomKeys(raw)
  if (hasBlockedRemoteUrl(vl)) {
    throw new Error('remote http(s) URLs in Vega data are blocked')
  }
  const bindings: CustomBindings = raw.bindings ?? {}
  const { rows, count } = rowCountOf(vl)
  const cellField = bindings.cellField ?? 'cell_id'
  const hasCellField = rows.some((r) => cellField in r)

  const width = Math.max(120, Math.floor(opts.width) - 16)
  const height = Math.max(100, Math.floor(opts.height) - 16)
  vl.$schema = undefined
  vl.width = vl.width ?? width
  vl.height = vl.height ?? height
  vl.autosize = vl.autosize ?? { type: 'fit', contains: 'padding' }
  vl.background = 'transparent'

  const pal = opts.palette
  const themeConfig: Record<string, unknown> = {
    background: 'transparent',
    title: { color: pal.text, fontSize: 12 },
    axis: {
      labelColor: pal.muted,
      titleColor: pal.text,
      domainColor: pal.axis,
      tickColor: pal.axis,
      gridColor: pal.grid,
      gridOpacity: 0.35,
    },
    legend: {
      labelColor: pal.text,
      titleColor: pal.text,
    },
    view: { stroke: 'transparent' },
    range: {
      category: ['#4e79a7', '#f28e2b', '#e15759', '#76b7b2', '#59a14f', '#edc948', '#b07aa1', '#ff9da7', '#9c755f', '#bab0ac'],
    },
  }
  vl.config = { ...themeConfig, ...((vl.config as Record<string, unknown>) ?? {}) }

  // Locus axis binding when requested and matching chromosome.
  if (opts.syncLocus !== false && opts.locus && bindings.locusAxis && vl.encoding && typeof vl.encoding === 'object') {
    const enc = { ...(vl.encoding as Record<string, Record<string, unknown>>) }
    const ax = bindings.locusAxis
    if (enc[ax] && typeof enc[ax] === 'object') {
      enc[ax] = {
        ...enc[ax],
        scale: { ...((enc[ax].scale as Record<string, unknown>) ?? {}), domain: [opts.locus.start, opts.locus.end] },
      }
      vl.encoding = enc
    }
  }

  // Selection highlight injection when data rows carry `cell_id` (or custom cellField).
  const existingParams = Array.isArray(vl.params) ? [...(vl.params as Record<string, unknown>[])] : []
  for (const [key, value] of workbenchEntries(opts.workbenchParams ?? {}, opts.workbenchControlKeys)) {
    const name = `workbench_${key}`
    const index = existingParams.findIndex((param) => param?.name === name)
    if (index >= 0) existingParams[index] = { name, value }
    else existingParams.push({ name, value })
  }
  if (opts.syncSelection !== false && hasCellField) {
    if (!existingParams.some((p) => p.name === 'uchrom_selected')) {
      existingParams.push({ name: 'uchrom_selected', value: opts.selectedCells ?? [] })
    }
    if (vl.encoding && typeof vl.encoding === 'object' && !vl.layer) {
      const enc = { ...(vl.encoding as Record<string, unknown>) }
      const fieldExpr = `datum[${JSON.stringify(cellField)}]`
      if (!enc.opacity) {
        enc.opacity = {
          condition: {
            test: `length(uchrom_selected) === 0 || indexof(uchrom_selected, ${fieldExpr}) >= 0`,
            value: 0.92,
          },
          value: 0.18,
        }
      }
      if (!enc.stroke) {
        enc.stroke = {
          condition: {
            test: `length(uchrom_selected) > 0 && indexof(uchrom_selected, ${fieldExpr}) >= 0`,
            value: pal.strong,
          },
          value: null,
        }
      }
      vl.encoding = enc
    }
  }

  let hasBrushParam = false
  if (opts.interactive !== false && isSimpleCartesianScatter(vl) && !existingParams.some((p) => p.name === 'uchrom_brush')) {
    existingParams.push({
      name: 'uchrom_brush',
      select: { type: 'interval', encodings: ['x', 'y'], clear: 'dblclick' },
    })
    hasBrushParam = true
  }
  if (existingParams.length) vl.params = existingParams

  const compiled = vegaLite.compile(vl as unknown as vegaLite.TopLevelSpec)
  return {
    vgSpec: compiled.spec,
    renderer: count > 5000 ? 'canvas' : 'svg',
    rowCount: count,
    rows,
    bindings,
    hasBrushParam,
  }
}

export function createSafeLoader(): vega.Loader {
  const loader = vega.loader()
  const origHttp = loader.http.bind(loader)
  loader.http = (uri: string, options?: Parameters<typeof origHttp>[1]) => {
    if (/^(https?:|\/\/|ftp:|file:)/i.test(uri.trim())) {
      return Promise.reject(new Error(`blocked external URL in Vega spec: ${uri}`))
    }
    return origHttp(uri, options ?? {})
  }
  return loader
}

export interface MountedVegaView {
  view: vega.View
  toSVG: () => Promise<string>
  updateSelectedCells: (cells: string[]) => Promise<void>
  updateWorkbenchParams: (params: Record<string, unknown>) => void
  destroy: () => void
}

export async function renderVegaLiteToSvgString(
  raw: VegaLiteCustomSpec,
  opts: { width: number; height: number; palette: Palette; selectedCells?: string[] },
): Promise<string> {
  const compiled = compileVegaLiteSpec(raw, { ...opts, interactive: false })
  const runtime = vega.parse(compiled.vgSpec)
  const view = new vega.View(runtime, { renderer: 'none', loader: createSafeLoader() })
  await view.runAsync()
  const svg = await view.toSVG()
  view.finalize()
  return svg
}

export async function mountVegaLite(
  container: HTMLElement,
  raw: VegaLiteCustomSpec,
  opts: {
    width: number
    height: number
    palette: Palette
    selectedCells: string[]
    locus: { chrom: string; start: number; end: number } | null
    syncLocus: boolean
    syncSelection: boolean
    onFocusCell: (cellId: string) => void
    onSelectCells: (cellIds: string[]) => void
    onSetLocus: (locus: { chrom: string; start: number; end: number }) => void
    workbenchParams?: Record<string, unknown>
    workbenchControlKeys?: string[]
  },
): Promise<MountedVegaView> {
  const compiled = compileVegaLiteSpec(raw, {
    width: opts.width,
    height: opts.height,
    palette: opts.palette,
    selectedCells: opts.selectedCells,
    locus: opts.locus,
    syncLocus: opts.syncLocus,
    syncSelection: opts.syncSelection,
    interactive: true,
    workbenchParams: opts.workbenchParams,
    workbenchControlKeys: opts.workbenchControlKeys,
  })
  const runtime = vega.parse(compiled.vgSpec)
  const view = new vega.View(runtime, {
    renderer: compiled.renderer,
    container,
    hover: true,
    loader: createSafeLoader(),
  })

  let destroyed = false
  let brushTimer: ReturnType<typeof setTimeout> | null = null

  view.addEventListener('click', (_ev, item) => {
    if (destroyed) return
    const datum = item?.datum as Record<string, unknown> | undefined
    if (!datum || typeof datum !== 'object') return
    const bound = extractDatumBindings([datum], compiled.bindings)
    if (bound.cellIds.length === 1) opts.onFocusCell(bound.cellIds[0])
    else if (bound.cellIds.length > 1) opts.onSelectCells(bound.cellIds)
    if (bound.locus && opts.syncLocus) opts.onSetLocus(bound.locus)
  })

  if (compiled.hasBrushParam && compiled.rows.length) {
    const enc = (raw.spec && typeof raw.spec === 'object' ? (raw.spec as Record<string, unknown>) : raw).encoding as
      | Record<string, { field?: string }>
      | undefined
    const xf = enc?.x?.field
    const yf = enc?.y?.field
    view.addSignalListener('uchrom_brush', (_name, val) => {
      if (destroyed) return
      if (brushTimer) clearTimeout(brushTimer)
      brushTimer = setTimeout(() => {
        brushTimer = null
        if (destroyed || !val || typeof val !== 'object') return
        const b = val as Record<string, [number, number] | undefined>
        const xr = xf ? b[xf] : undefined
        const yr = yf ? b[yf] : undefined
        if (!xr && !yr) return
        const hitRows = compiled.rows.filter((r) => {
          if (xr && xf) {
            const xv = Number(r[xf])
            if (!Number.isFinite(xv) || xv < Math.min(xr[0], xr[1]) || xv > Math.max(xr[0], xr[1])) return false
          }
          if (yr && yf) {
            const yv = Number(r[yf])
            if (!Number.isFinite(yv) || yv < Math.min(yr[0], yr[1]) || yv > Math.max(yr[0], yr[1])) return false
          }
          return true
        })
        if (!hitRows.length) return
        const bound = extractDatumBindings(hitRows, compiled.bindings)
        if (bound.cellIds.length) opts.onSelectCells(bound.cellIds)
        else if (bound.locus && opts.syncLocus) opts.onSetLocus(bound.locus)
      }, 120)
    })
  }

  await view.runAsync()

  let workbenchFrame: number | null = null
  let pendingWorkbenchParams = new Map<string, WorkbenchParamValue>()
  const updateWorkbenchParams = (params: Record<string, unknown>) => {
    if (destroyed) return
    pendingWorkbenchParams = new Map(workbenchEntries(params, opts.workbenchControlKeys))
    if (workbenchFrame !== null) return
    const flush = () => {
      workbenchFrame = null
      if (destroyed) return
      const next = pendingWorkbenchParams
      pendingWorkbenchParams = new Map()
      let changed = false
      for (const [key, value] of next) {
        try {
          view.signal(`workbench_${key}`, value)
          changed = true
        } catch {
          /* a plot may not declare every workbench parameter */
        }
      }
      if (changed) void view.runAsync().catch(() => undefined)
    }
    workbenchFrame = typeof requestAnimationFrame === 'function' ? requestAnimationFrame(flush) : (setTimeout(flush, 0) as unknown as number)
  }

  return {
    view,
    toSVG: () => view.toSVG(),
    updateSelectedCells: async (cells: string[]) => {
      if (destroyed) return
      if (opts.syncSelection) {
        try {
          view.signal('uchrom_selected', cells)
          await view.runAsync()
        } catch {
          /* spec without uchrom_selected signal */
        }
      }
    },
    updateWorkbenchParams,
    destroy: () => {
      destroyed = true
      if (brushTimer) {
        clearTimeout(brushTimer)
        brushTimer = null
      }
      if (workbenchFrame !== null) {
        if (typeof cancelAnimationFrame === 'function') cancelAnimationFrame(workbenchFrame)
        else clearTimeout(workbenchFrame)
        workbenchFrame = null
      }
      view.finalize()
    },
  }
}

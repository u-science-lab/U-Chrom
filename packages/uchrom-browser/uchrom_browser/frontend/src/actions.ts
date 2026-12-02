/**
 * Browser actions — the one implementation behind every non-GUI caller: the control channel
 * (`control.ts`, used by `uchrom_browser.connect()`), WebMCP tools (`webmcp.ts`) and tests.
 * They call the same store functions as the GUI, so anything done here is something a researcher
 * could click.  Names and arguments are defined in `uchrom_browser/ui_tools.json`.
 */

import { fetchGroupCells, listDatasets, registerGroup } from './api'
import type { VisualAnnotation } from './annotations'
import { CAPTURE_MIME, capturePane, getCameraHook, type CameraPreset } from './capture'
import { parseColorScale } from './colormaps'
import { extractWorkbenchInitialState, parseCustomSpec, parseCustomState, type CompareMode, type CustomViewSpec } from './customSpec'
import { FIELD_PREFIX, fieldGroupRef, SAME_AS_VIEW, type RowScopeSpec, type ScopeSpec } from './groups'
import type { GenomeRow } from './genomeRows'
import { clampLocus, datasetChroms } from './genome'
import { clearMatrixCache } from './matrixCache'
import { EMPTY_ANNOTATIONS, activeView, useStore } from './store'
import { triageTargetLocus } from './triage'
import { resolveLocus } from './useLocus'
import { LAYOUTS, addPane, removePane, setLayout, updatePane, type Pane, type PaneType, type StatsKind, type WsLayout } from './workspace'
import toolDefs from '../../ui_tools.json'

export type ActionArgs = Record<string, unknown>
export type Action = (args: ActionArgs) => Promise<unknown>

export interface ToolDef {
  name: string
  description: string
  inputSchema: Record<string, unknown>
  annotations?: Record<string, unknown>
}
export const TOOLS: ToolDef[] = (toolDefs as { tools: ToolDef[] }).tools

function ctx() {
  const s = useStore.getState()
  const ds = s.datasets.find((d) => d.id === s.activeDatasetId)
  if (!ds) throw new Error('no dataset is open')
  return { s, ds, view: activeView(s) }
}

function resolveTargetDataset(datasetIdArg?: unknown) {
  const s = useStore.getState()
  const targetId = optStr(datasetIdArg) ?? s.activeDatasetId
  if (!targetId) throw new Error('no dataset is open')
  const ds = s.datasets.find((d) => d.id === targetId)
  if (!ds) throw new Error(`unknown dataset: ${targetId}`)
  return { s, ds }
}

async function focusAnnotationTarget(ann: VisualAnnotation): Promise<void> {
  if (useStore.getState().activeDatasetId !== ann.dataset_id) {
    useStore.getState().setActiveDataset(ann.dataset_id)
  }
  const s = useStore.getState()
  const ds = s.datasets.find((d) => d.id === ann.dataset_id)
  if (ds && ann.chrom && typeof ann.start === 'number') {
    const loc = triageTargetLocus(
      {
        id: ann.id,
        label: ann.label,
        chrom: ann.chrom,
        start: ann.start,
        end: ann.end ?? undefined,
        chrom2: ann.chrom2 ?? undefined,
        start2: ann.start2 ?? undefined,
        end2: ann.end2 ?? undefined,
      },
      datasetChroms(ds),
    )
    if (loc) s.setLocus(loc)
  }
  if (ann.cells?.length) {
    await ACTIONS.select_cells({ cells: ann.cells })
  } else if (ann.cell_id) {
    if ((s.cells[ann.dataset_id] ?? []).some((c) => c.cell_id === ann.cell_id)) {
      s.focusCell(ann.cell_id)
    }
  }
  if (ann.space?.startsWith('spatial:')) {
    const [, spKey, regName] = ann.space.split(':')
    useStore.getState().setWorkspace((ws) => {
      let next = ws
      for (const p of ws.panes) {
        if (p.type === 'spatial') {
          next = updatePane(next, p.id, {
            ...(spKey ? { spatialKey: spKey } : {}),
            ...(regName ? { region: regName } : {}),
          })
        }
      }
      return next
    })
  } else if (ann.space?.startsWith('embedding:')) {
    const rest = ann.space.slice('embedding:'.length)
    const [embKey, dimPair] = rest.split(':')
    let parsedDims: [number, number] = [0, 1]
    if (dimPair) {
      const parts = dimPair.split(',').map((n) => Number(n))
      if (parts.length === 2 && Number.isInteger(parts[0]) && Number.isInteger(parts[1]) && parts[0] >= 0 && parts[1] >= 0) {
        parsedDims = [parts[0], parts[1]]
      }
    }
    if (embKey) {
      useStore.getState().setWorkspace((ws) => {
        let next = ws
        for (const p of ws.panes) {
          if (p.type === 'embedding') next = updatePane(next, p.id, { embeddingKey: embKey, dims: parsedDims })
        }
        return next
      })
    }
  }
}

const str = (v: unknown, name: string): string => {
  if (typeof v !== 'string' || !v) throw new Error(`${name} must be a non-empty string`)
  return v
}
const optStr = (v: unknown): string | null => (typeof v === 'string' && v ? v : null)

/** A cells argument → a view scope: 'focus' | 'all' | a group reference | a cell id. */
export function parseCells(spec: unknown, cellIds: ReadonlySet<string>, groupIds: ReadonlySet<string>): ScopeSpec {
  const v = optStr(spec) ?? 'focus'
  if (v === 'focus') return { kind: 'focus' }
  if (v === 'all') return { kind: 'all' }
  if (v.startsWith(FIELD_PREFIX) || groupIds.has(v) || /^g[0-9a-f]{12}$/.test(v)) return { kind: 'group', group: v }
  if (cellIds.has(v)) return { kind: 'cell', cell: v }
  throw new Error(`unknown cells: ${v} (use 'focus', 'all', a cell id or a group reference)`)
}

function rowScope(spec: unknown, cellIds: ReadonlySet<string>, groupIds: ReadonlySet<string>): RowScopeSpec | undefined {
  if (spec === undefined || spec === null || spec === 'view') return spec === 'view' ? SAME_AS_VIEW : undefined
  return parseCells(spec, cellIds, groupIds)
}

/** open_view rows → Genome rows ({kind:'track'|'distance'|'contacts'|'intervals', …}). */
export function genomeRows(rows: unknown, cellIds: ReadonlySet<string>, groupIds: ReadonlySet<string>): Omit<GenomeRow, 'id'>[] {
  if (!Array.isArray(rows)) return []
  return rows.map((r, i) => {
    const o = (r ?? {}) as Record<string, unknown>
    const scope = rowScope(o.cells, cellIds, groupIds)
    const scaleGroup = optStr(o.scale_group) ?? optStr(o.scaleGroup)
    const color = parseColorScale(o.color)
    const base = {
      ...(scope ? { scope } : {}),
      ...(scaleGroup ? { scaleGroup } : {}),
      ...(color ? { color } : {}),
    }
    switch (o.kind) {
      case 'track':
        return { kind: 'track', track: str(o.track, `rows[${i}].track`), ...base }
      case 'distance':
        return { kind: 'matrix', source: 'distance', stat: (optStr(o.stat) ?? 'median') as GenomeRow['stat'], ...base }
      case 'contacts': {
        const ratio = optStr(o.ratio_to)
        const smooth = typeof o.smooth === 'number' && o.smooth >= 1 && o.smooth % 2 === 1 ? o.smooth : undefined
        return { kind: 'matrix', source: str(o.source, `rows[${i}].source`), ...base, ...(ratio ? { ratioTo: ratio } : {}), ...(smooth ? { smooth } : {}) }
      }
      case 'intervals':
        return { kind: 'intervals', key: str(o.key, `rows[${i}].key`) }
      default:
        throw new Error(`rows[${i}].kind must be track, distance, contacts or intervals`)
    }
  }) as Omit<GenomeRow, 'id'>[]
}

function paneInfo(p: Pane) {
  return {
    pane: p.id,
    type: p.type,
    cells: p.scope ?? { kind: 'focus' },
    stats: p.statsKind ?? null,
    ...(p.type === 'stats'
      ? {
          chrom_scope: p.chromScope ?? 'all',
          ...(p.rgUnit ? { rg_unit: p.rgUnit } : {}),
          ...(p.source !== undefined ? { source: p.source } : {}),
        }
      : {}),
    ...(p.type === 'matrix' && p.source !== undefined ? { source: p.source } : {}),
    embedding: p.embeddingKey,
    ...(p.scaleGroup ? { scale_group: p.scaleGroup } : {}),
    ...(p.type === 'custom'
      ? {
          custom_title: p.customTitle ?? null,
          artifact_id: p.artifactId ?? null,
          compare_mode: p.compareMode ?? null,
        }
      : {}),
  }
}

/** Canonical workspace snapshot shared by `describe_workspace` and AG-UI state sync. */
export function getWorkspaceSnapshot(): Record<string, unknown> | null {
  const s = useStore.getState()
  const ds = s.datasets.find((d) => d.id === s.activeDatasetId)
  if (!ds) return null
  const view = activeView(s)
  return {
    dataset: {
      id: ds.id,
      name: ds.name,
      path: ds.path,
      n_cells: ds.n_cells,
      n_spots: ds.n_spots,
      cell_fields: (ds.cell_fields ?? []).map((f) => ({ name: f.name, kind: f.kind, ...(f.overlay ? { overlay: true } : {}) })),
      embeddings: (ds.embeddings ?? []).map((e) => e.key),
      tracks: (ds.tracks ?? []).map((t) => t.name),
      contact_maps: (ds.contact_maps ?? []).map((m) => m.key),
      overlays: ds.overlays ?? [],
      overlay_revision: ds.overlay_revision ?? 0,
    },
    views: s.workspace.panes.map(paneInfo),
    active_view: s.workspace.activePane,
    layout: s.workspace.layout,
    focus: { cell: view.focusCell, group: view.focusGroup },
    selection: view.selection ? { group: view.selection.id, n_cells: view.selection.cells.length, cells: view.selection.cells } : null,
    saved_groups: (s.savedGroups[ds.name] ?? []).map((g) => ({ group: g.id, name: g.name, n_cells: g.cells.length })),
    locus: resolveLocus(view.locus, datasetChroms(ds)),
    annotations: s.annotations[ds.id] ?? EMPTY_ANNOTATIONS,
    custom_state: Object.fromEntries(
      s.workspace.panes
        .map((pane) => [pane.id, s.customState[ds.id]?.[pane.id]])
        .filter((entry): entry is [string, Record<string, unknown>] => entry[1] !== undefined),
    ),
    active_interrupt: s.activeInterrupt
      ? {
          id: s.activeInterrupt.id,
          kind: s.activeInterrupt.kind,
          title: s.activeInterrupt.title,
          dataset_id: s.activeInterrupt.dataset_id,
          status: s.activeInterrupt.status,
          cursor: s.triageIndex,
        }
      : null,
  }
}

async function toBase64(blob: Blob): Promise<string> {
  const buf = new Uint8Array(await blob.arrayBuffer())
  let s = ''
  for (let i = 0; i < buf.length; i += 0x8000) s += String.fromCharCode(...buf.subarray(i, i + 0x8000))
  return btoa(s)
}

function applyCustomArgs(opts: Partial<Omit<Pane, 'id' | 'type'>>, args: ActionArgs, datasetId?: string): CustomViewSpec | undefined {
  const parsed = args.spec === undefined ? undefined : parseCustomSpec(args.spec)
  if (optStr(args.title)) opts.customTitle = optStr(args.title)
  if (optStr(args.artifact_id)) {
    opts.artifactId = optStr(args.artifact_id)
    if (datasetId) opts.customSpecDatasetId = datasetId
  }
  if (parsed) {
    opts.artifactId = null
    opts.customTitle = opts.customTitle ?? parsed.title ?? null
    if (datasetId) opts.customSpecDatasetId = datasetId
    const rawLen = JSON.stringify(parsed).length
    opts.customSpec = rawLen <= 16_384 ? parsed as unknown as Record<string, unknown> : undefined
  }
  const cm = optStr(args.compare_mode)
  if (cm) {
    if (!['single', 'split', 'swipe', 'blend'].includes(cm)) throw new Error(`compare_mode must be single, split, swipe or blend`)
    opts.compareMode = cm as CompareMode
  }
  if (typeof args.swipe === 'number' && Number.isFinite(args.swipe)) opts.swipe = Math.max(0, Math.min(1, args.swipe))
  if (typeof args.opacity === 'number' && Number.isFinite(args.opacity)) opts.blendOpacity = Math.max(0, Math.min(1, args.opacity))
  if (typeof args.sync_locus === 'boolean') opts.syncLocus = args.sync_locus
  if (typeof args.sync_selection === 'boolean') opts.syncSelection = args.sync_selection
  return parsed
}

function prepareCustomState(spec: CustomViewSpec | undefined, patch: unknown, current?: Record<string, unknown>) {
  if (spec?.kind !== 'workbench' && patch === undefined) return undefined
  const defaults = spec?.kind === 'workbench' ? extractWorkbenchInitialState(spec) : {}
  return parseCustomState({ ...defaults, ...current, ...(patch === undefined ? {} : parseCustomState(patch)) })
}

export const ACTIONS: Record<string, Action> = {
  async describe_workspace() {
    const snap = getWorkspaceSnapshot()
    if (!snap) throw new Error('no dataset is open')
    return snap
  },

  async get_selection() {
    const { s, ds, view } = ctx()
    if (view.selection) return { cells: view.selection.cells, group: view.selection.id, name: null, source: 'lasso' }
    if (view.focusGroup) {
      const saved = (s.savedGroups[ds.name] ?? []).find((g) => g.id === view.focusGroup)
      if (saved) return { cells: saved.cells, group: saved.id, name: saved.name, source: 'group' }
      const r = await fetchGroupCells(ds.id, view.focusGroup)
      return { cells: r.cells, group: view.focusGroup, name: r.name, source: 'group' }
    }
    if (view.focusCell) return { cells: [view.focusCell], group: null, name: null, source: 'cell' }
    return { cells: [], group: null, name: null, source: 'none' }
  },

  async select_cells(args) {
    const { s, ds } = resolveTargetDataset(args.dataset_id)
    const cells = args.cells
    if (!Array.isArray(cells) || !cells.length) throw new Error('cells must be a non-empty list of cell ids')
    const reg = await registerGroup(ds.id, cells.map(String), optStr(args.name))
    const canonical = await fetchGroupCells(ds.id, reg.id)
    s.setSelection({ id: reg.id, cells: canonical.cells }, ds.id)
    if (optStr(args.name) && useStore.getState().activeDatasetId === ds.id) {
      useStore.getState().saveSelection(optStr(args.name)!)
    }
    return { group: reg.id, cells: canonical.cells, n_cells: canonical.n_cells, n_unknown: reg.n_unknown }
  },

  async list_groups() {
    const { s, ds } = ctx()
    const auto = (ds.cell_fields ?? [])
      .filter((f) => f.kind === 'category')
      .flatMap((f) => (f.categories ?? []).map((c) => ({ group: fieldGroupRef(f.name, c.value), field: f.name, value: c.value, n_cells: c.count })))
    const saved = (s.savedGroups[ds.name] ?? []).map((g) => ({ group: g.id, name: g.name, n_cells: g.cells.length }))
    return { automatic: auto, saved }
  },

  async focus(args) {
    const { s } = ctx()
    const cell = optStr(args.cell)
    const group = optStr(args.group)
    if (cell && group) throw new Error('give cell or group, not both')
    if (group) s.focusGroup(group)
    else if (cell) {
      const { ds } = ctx()
      if (!(s.cells[ds.id] ?? []).some((c) => c.cell_id === cell)) throw new Error(`unknown cell: ${cell}`)
      s.focusCell(cell)
    } else {
      s.focusGroup(null)
      s.focusCell(null)
    }
    return { cell, group }
  },

  async set_locus(args) {
    const { s, ds } = ctx()
    const chrom = str(args.chrom, 'chrom')
    const c = datasetChroms(ds).find((x) => x.name === chrom)
    if (!c) throw new Error(`unknown chromosome: ${chrom}`)
    const start = typeof args.start === 'number' ? args.start : c.start
    const end = typeof args.end === 'number' ? args.end : c.end
    if (!(end > start)) throw new Error('end must be greater than start')
    const locus = clampLocus({ chrom, start, end }, c)
    s.setLocus(locus)
    return locus
  },

  async open_view(args) {
    const { s, ds } = ctx()
    const type = str(args.type, 'type') as PaneType
    if (!['3d', 'spatial', 'embedding', 'genome', 'matrix', 'stats', 'custom'].includes(type)) throw new Error(`unknown view type: ${type}`)
    const cellIds = new Set((s.cells[ds.id] ?? []).map((c) => c.cell_id))
    const groupIds = new Set((s.savedGroups[ds.name] ?? []).map((g) => g.id))
    const opts: Partial<Omit<Pane, 'id' | 'type'>> = {}
    const scope = parseCells(args.cells, cellIds, groupIds)
    if (scope.kind !== 'focus') opts.scope = scope
    if (type === 'genome' && args.rows) {
      let rows: GenomeRow[] = []
      for (const r of genomeRows(args.rows, cellIds, groupIds)) rows = [...rows, { ...r, id: `R${rows.length + 1}` }]
      opts.genomeRows = { [ds.name]: rows }
    }
    if (type === 'stats') {
      const sk = optStr(args.stats)
      if (sk !== undefined && sk !== 'rg' && sk !== 'scaling' && sk !== 'ps' && sk !== 'hist' && sk !== 'scatter')
        throw new Error(`stats must be 'rg', 'scaling', 'ps', 'hist' or 'scatter'`)
      if (sk) opts.statsKind = sk as StatsKind
      if (args.chrom_scope !== undefined && args.chrom_scope !== 'all' && args.chrom_scope !== 'locus' && args.chrom_scope !== 'window')
        throw new Error(`chrom_scope must be 'all', 'locus' or 'window'`)
      if (args.chrom_scope === 'all' || args.chrom_scope === 'locus' || args.chrom_scope === 'window') opts.chromScope = args.chrom_scope
      if (args.rg_unit !== undefined && args.rg_unit !== 'trace' && args.rg_unit !== 'cell')
        throw new Error(`rg_unit must be 'trace' or 'cell'`)
      if (args.rg_unit === 'trace' || args.rg_unit === 'cell') opts.rgUnit = args.rg_unit
      if (optStr(args.source)) opts.source = optStr(args.source)
      if (Array.isArray(args.compare_groups)) opts.compareGroups = args.compare_groups.map(String)
      if (optStr(args.field_x)) opts.fieldX = optStr(args.field_x)
      if (optStr(args.field_y)) opts.fieldY = optStr(args.field_y)
    }
    if (type === 'embedding' && optStr(args.embedding)) opts.embeddingKey = optStr(args.embedding)
    if (type === 'matrix') {
      if (optStr(args.source)) opts.source = optStr(args.source)
      if (optStr(args.scale_group)) opts.scaleGroup = optStr(args.scale_group)
    }
    if (type === 'spatial') {
      if (optStr(args.spatial)) opts.spatialKey = optStr(args.spatial)
      if (optStr(args.region)) opts.region = optStr(args.region)
      if (typeof args.image_opacity === 'number') opts.imageOpacity = Math.max(0, Math.min(1, args.image_opacity))
    }
    const parsed = type === 'custom' ? applyCustomArgs(opts, args, ds.id) : undefined
    const state = type === 'custom' ? prepareCustomState(parsed, args.custom_state) : undefined
    let id = ''
    s.setWorkspace((ws) => {
      const next = addPane(ws, type, opts)
      id = next.activePane
      return next
    })
    if (parsed) s.setCustomSpec(id, parsed, ds.id)
    if (state) s.setCustomState(id, state, { replace: true, datasetId: ds.id })
    return { pane: id }
  },

  async update_view(args) {
    const { s, ds } = ctx()
    const paneId = str(args.pane, 'pane')
    const cur = s.workspace.panes.find((p) => p.id === paneId)
    if (!cur) throw new Error(`no view ${paneId}`)
    const patch: Partial<Omit<Pane, 'id'>> = {}
    if (args.scale_group !== undefined) patch.scaleGroup = optStr(args.scale_group)
    const parsed = cur.type === 'custom' ? applyCustomArgs(patch, args, ds.id) : undefined
    const state = cur.type === 'custom' ? prepareCustomState(parsed, args.custom_state, s.customState[ds.id]?.[paneId]) : undefined
    s.setWorkspace((ws) => updatePane(ws, paneId, patch))
    if (parsed) s.setCustomSpec(paneId, parsed, ds.id)
    if (state) s.setCustomState(paneId, state, { replace: true, datasetId: ds.id })
    return { pane: paneId }
  },

  async get_custom_state(args) {
    const { s, ds } = ctx()
    const pane = optStr(args.pane) ?? s.workspace.activePane
    if (!s.workspace.panes.some((item) => item.id === pane)) throw new Error(`no view ${pane}`)
    return { dataset_id: ds.id, pane, state: s.customState[ds.id]?.[pane] ?? {} }
  },

  async set_custom_state(args) {
    const { s, ds } = ctx()
    const pane = optStr(args.pane) ?? s.workspace.activePane
    if (!s.workspace.panes.some((item) => item.id === pane)) throw new Error(`no view ${pane}`)
    if (!args.state || typeof args.state !== 'object' || Array.isArray(args.state)) throw new Error('state must be an object')
    s.setCustomState(pane, args.state as Record<string, unknown>, { replace: args.replace === true, datasetId: ds.id })
    return { dataset_id: ds.id, pane, state: useStore.getState().customState[ds.id]?.[pane] ?? {} }
  },

  async refresh_dataset(args) {
    const s = useStore.getState()
    const targetId = optStr(args.dataset_id) ?? s.activeDatasetId
    if (!targetId) throw new Error('no dataset is open')
    const all = await listDatasets()
    const found = all.find((d) => d.id === targetId)
    if (!found) throw new Error(`unknown dataset: ${targetId}`)
    s.refreshDataset(found)
    clearMatrixCache(found.id)
    const current = useStore.getState().datasets.find((d) => d.id === targetId) ?? found
    return {
      id: current.id,
      overlay_revision: current.overlay_revision ?? 0,
      overlays: current.overlays ?? [],
    }
  },

  async show_view(args) {
    const { s } = ctx()
    const pane = str(args.pane, 'pane')
    if (!s.workspace.panes.some((p) => p.id === pane)) throw new Error(`no view ${pane}`)
    s.setWorkspace((ws) => ({ ...ws, activePane: pane, maximized: null }))
    return { pane }
  },

  async close_view(args) {
    const { s } = ctx()
    const pane = str(args.pane, 'pane')
    if (!s.workspace.panes.some((p) => p.id === pane)) throw new Error(`no view ${pane}`)
    s.setWorkspace((ws) => removePane(ws, pane))
    return { pane }
  },

  async arrange(args) {
    const { s } = ctx()
    const layout = str(args.layout, 'layout') as WsLayout
    if (!LAYOUTS.includes(layout)) throw new Error(`unknown layout: ${layout} (tabs or grid)`)
    s.setWorkspace((ws) => setLayout(ws, layout))
    return { layout }
  },

  async color_by(args) {
    const { s, ds } = ctx()
    const field = str(args.field, 'field')
    if (!(ds.cell_fields ?? []).some((f) => f.name === field)) throw new Error(`unknown cell field: ${field}`)
    s.setOverviewColor('field')
    useStore.getState().setCellField(field)
    return { field }
  },

  async add_annotation(args) {
    const { s, ds } = resolveTargetDataset(args.dataset_id)
    const ann = s.addAnnotation(ds.id, { ...args, author: args.author === 'user' ? 'user' : 'agent' })
    if (args.focus === true) await focusAnnotationTarget(ann)
    const count = (useStore.getState().annotations[ds.id] ?? EMPTY_ANNOTATIONS).length
    return { ...ann, annotation: ann, count }
  },

  async list_annotations(args) {
    const { s, ds } = resolveTargetDataset(args.dataset_id)
    let list = [...(s.annotations[ds.id] ?? EMPTY_ANNOTATIONS)]
    const author = optStr(args.author)
    if (author && author !== 'all') list = list.filter((a) => a.author === author)
    const kind = optStr(args.kind)
    if (kind) list = list.filter((a) => a.kind === kind)
    return { dataset_id: ds.id, annotations: list, count: list.length }
  },

  async remove_annotation(args) {
    const { s, ds } = resolveTargetDataset(args.dataset_id)
    const clearAll = args.clear_all === true
    const id = optStr(args.id)
    if (!clearAll && !id) throw new Error('provide id or clear_all=true')
    const removed = s.removeAnnotation(ds.id, id, clearAll)
    const count = (useStore.getState().annotations[ds.id] ?? EMPTY_ANNOTATIONS).length
    return { removed, count }
  },

  async focus_annotation(args) {
    const { s, ds } = resolveTargetDataset(args.dataset_id)
    const id = str(args.id, 'id')
    const ann = (s.annotations[ds.id] ?? EMPTY_ANNOTATIONS).find((a) => a.id === id)
    if (!ann) throw new Error(`unknown annotation: ${id}`)
    await focusAnnotationTarget(ann)
    return { ...ann, annotation: ann }
  },

  async capture_view(args) {
    const s = useStore.getState()
    const id = optStr(args.pane) ?? s.workspace.activePane
    const pane = s.workspace.panes.find((p) => p.id === id)
    const body = document.querySelector<HTMLElement>(`.pane-body[data-pane="${id}"]`)
    if (!pane || !body) throw new Error(`no view ${id}`)
    // let a just-opened view draw first
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))
    const format = optStr(args.format) ?? 'png'
    if (format !== 'png' && format !== 'svg' && format !== 'pdf') throw new Error(`format must be png, svg or pdf, not ${format}`)
    const includeDiagnostics = args.include_diagnostics === true
    const presetsRaw = Array.isArray(args.camera_presets) ? args.camera_presets.map(String) : null
    if (presetsRaw) {
      for (const p of presetsRaw) {
        if (!['current', 'xy', 'xz', 'yz'].includes(p)) throw new Error(`unknown camera preset: ${p}`)
      }
      if (pane.type !== '3d') throw new Error('camera_presets is only supported for 3d views')
    }
    const camHook = presetsRaw && pane.type === '3d' ? getCameraHook(id) : undefined
    let views: Record<string, { data_base64: string; width: number; height: number }> | undefined
    if (camHook && presetsRaw && presetsRaw.length) {
      views = await camHook.withPresets(presetsRaw as CameraPreset[], async () => {
        await new Promise((r) => requestAnimationFrame(() => r(undefined)))
        const cap = await capturePane(body, pane, format)
        return { data_base64: await toBase64(cap.blob), width: cap.width, height: cap.height }
      })
    }
    const { blob, filename, width, height, notes, diagnostics } = await capturePane(body, pane, format, { includeDiagnostics })
    const data = await toBase64(blob)
    return {
      data_base64: data,
      ...(format === 'png' ? { png_base64: data } : {}),
      mime: CAPTURE_MIME[format],
      format,
      width,
      height,
      filename,
      notes,
      ...(diagnostics ? { diagnostics } : {}),
      ...(views ? { views } : {}),
    }
  },
}

/** Run one action by name (used by the control channel and WebMCP). */
export async function runAction(name: string, args: ActionArgs = {}): Promise<unknown> {
  const f = ACTIONS[name]
  if (!f) throw new Error(`unknown action: ${name}`)
  return f(args ?? {})
}

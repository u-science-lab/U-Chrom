/**
 * Multi-pane workspace: views (3-D, embedding, …) are equal peers laid out
 * as tabs, columns, rows or a grid.  Pure functions — the store wraps them.
 */

import { migrateRows, parseRows, type GenomeRow } from './genomeRows'
import { MAX_EXPLODE } from './render/explode'
import { parseColorScale, type ColorScaleSetting } from './colormaps'
import { parseEmbStyle, type EmbStyleSetting } from './embeddingStyle'
import { FOCUS, parseScopeSpec, type ScopeSpec } from './groups'
import type { EmbeddingInfo, Layer, LayerStyle } from './types'

/** 'genome': combined tracks + matrix triangles on one axis (was 'tracks'). */
export type PaneType = '3d' | 'spatial' | 'embedding' | 'genome' | 'matrix' | 'stats' | 'custom'
export type WsLayout = 'tabs' | 'grid'
export type StatsKind = 'rg' | 'scaling' | 'ps' | 'hist' | 'scatter'
export type TrackAgg = 'mean' | 'median' | 'max'
export type DistanceStat = 'median' | 'mean' | 'contact'

/** Per-pane settings of the genome-coordinate views (all optional). */
export interface PaneOptions {
  /** 3d: layers (by name) hidden in this view */
  hiddenLayers?: string[]
  /** 3d: only this trace of the pinned cell (a trace view) */
  trace?: string
  /** 3d: chromosomes separated (render/explode.ts): each copy moved away from its cell's centre by
   *  this × its centroid's distance from it; absent / 0 = the structure as it is */
  explode?: number
  /** 3d: this view's style changes per layer name (render mode, colour, …) over the layer's own
   *  style — each 3-D view is styled on its own */
  layerStyles?: Record<string, Partial<LayerStyle>>
  /** genome: rows of the combined view per dataset name (absent → defaults for that dataset) */
  genomeRows?: Record<string, GenomeRow[]>
  /** genome: preferred track names for the default rows (from old Tracks panes) */
  tracks?: string[] | null
  /** default aggregate of track rows that have none of their own (older layouts) */
  agg?: TrackAgg
  /** matrix: a contact-map key, or 'distance' (null → first contact map, else distance) */
  source?: string | null
  balance?: boolean
  resolution?: number | null
  stat?: DistanceStat
  threshold?: number | null
  /** stats */
  statsKind?: StatsKind
  fieldX?: string | null
  fieldY?: string | null
  /** stats rg / scaling / ps: all chromosomes, whole locus chromosome, or locus [start, end) window */
  chromScope?: 'all' | 'locus' | 'window'
  /** stats rg: per-trace (default) or per-cell median distribution */
  rgUnit?: 'trace' | 'cell'
  /** stats rg / scaling / ps: groups overlaid in their colours (group refs) */
  compareGroups?: string[]
  /** matrix: colour scale changes from the defaults (absent = defaults) */
  color?: ColorScaleSetting
  /** embedding / spatial: point style and colouring changes from the defaults (absent = defaults) */
  embStyle?: EmbStyleSetting
  /** spatial: cell-position key (null → the first set, sets with images first) */
  spatialKey?: string | null
  /** spatial: region (section / FOV) shown (null → the first) */
  region?: string | null
  /** spatial: opacity of the region's image (0 hides it; absent → 1) */
  imageOpacity?: number
  /** matrix: shared colour-scale lock group across rows/panes */
  scaleGroup?: string | null
  /** custom: server artifact id, title, owning dataset id, lightweight inline spec (<16KB) and comparison settings */
  artifactId?: string | null
  customTitle?: string | null
  customSpecDatasetId?: string
  customSpec?: Record<string, unknown>
  compareMode?: 'single' | 'split' | 'swipe' | 'blend'
  swipe?: number
  blendOpacity?: number
  syncLocus?: boolean
  syncSelection?: boolean
}

export interface Pane extends PaneOptions {
  id: string
  type: PaneType
  /** which cells the view shows (absent = follow the focus); see groups.ts ScopeSpec */
  scope?: ScopeSpec
  /** embedding panes: cellm key (null → default UMAP > t-SNE > PCA) */
  embeddingKey: string | null
  /** embedding panes: the two components shown */
  dims: [number, number]
}

/** What a dataset offers — decides the default views. */
export interface DataKind {
  hasEmbeddings: boolean
  hasCoords: boolean
  hasTracks: boolean
  hasContactMaps?: boolean
  /** cell positions (cd.cell_positions) */
  hasSpatial?: boolean
  /** several cells (cell-level statistics, groups) */
  manyCells?: boolean
  /** a handful of cells (at most FEW_CELLS): no Embedding view by default — a few points show no structure */
  fewCells?: boolean
}

/** At most this many cells: the default views leave out the Embedding, and the views open on all cells (side by
 *  side), not on the first one. */
export const FEW_CELLS = 50

export interface WorkspaceState {
  layout: WsLayout
  panes: Pane[]
  activePane: string
  /** 'grid': column widths / row heights as fractions (sum 1; equal when absent or stale) */
  gridCols?: number[]
  gridRows?: number[]
  /** pane shown alone (all others kept mounted but hidden), or null */
  maximized: string | null
  /** the views of the default layout this one started from (paneSignature): while its views are those, it gives
   *  way to a newer default (followsNewDefault) — only a layout whose views were added or removed is kept */
  basis?: string
}

export const LAYOUTS: WsLayout[] = ['tabs', 'grid']
export const PANE_TYPES: PaneType[] = ['3d', 'spatial', 'embedding', 'genome', 'matrix', 'stats', 'custom']
export const PANE_LABEL: Record<PaneType, string> = {
  '3d': '3D',
  spatial: 'Spatial',
  embedding: 'Embedding',
  genome: 'Genome',
  matrix: 'Matrix',
  stats: 'Stats',
  custom: 'Custom',
}

/**
 * The views a dataset can fill: 3D needs 3-D spots, Spatial cell positions,
 * Embedding cell embeddings, Genome spots / tracks / contact maps, Matrix
 * spots (distances) or contact maps, Stats spots or several cells (cell
 * fields).  In PANE_TYPES order.
 */
export function supportedPaneTypes(k: DataKind): PaneType[] {
  const ok: Record<PaneType, boolean> = {
    '3d': k.hasCoords,
    spatial: !!k.hasSpatial,
    embedding: k.hasEmbeddings,
    genome: k.hasCoords || k.hasTracks || !!k.hasContactMaps,
    matrix: k.hasCoords || !!k.hasContactMaps,
    stats: k.hasCoords || !!k.manyCells || !!k.hasContactMaps,
    custom: false,
  }
  return PANE_TYPES.filter((t) => ok[t])
}
export const MIN_FRAC = 0.1

const pane = (id: string, type: PaneType): Pane => ({ id, type, embeddingKey: null, dims: [0, 1] })

/** Default share of the grid's first column and first row when the 3-D view is the first of several. */
export const MAIN_3D = { col: 0.6, row: 0.62 }

/** `n` fractions, the first `first` and the rest equal. */
const firstLarger = (n: number, first: number): number[] =>
  n <= 1 ? [1] : [first, ...Array.from({ length: n - 1 }, () => (1 - first) / (n - 1))]

/**
 * Default views follow the data: every view the dataset can fill
 * (:func:`supportedPaneTypes`), in a grid — a single view fills the space —
 * except Matrix when there is a Genome view, whose matrix rows show the same
 * maps, and Embedding for a handful of cells (`fewCells`; still in the + View menu).  Data that fills none gets a Matrix view.  A 3-D view first of several
 * gets the larger part of the grid (MAIN_3D: its column and its row); the
 * others share the rest.  A bare boolean means "has embeddings" with 3-D
 * coords (older callers).
 */
export function defaultWorkspace(kind: boolean | DataKind): WorkspaceState {
  const k: DataKind = typeof kind === 'boolean' ? { hasEmbeddings: kind, hasCoords: true, hasTracks: false } : kind
  const all = supportedPaneTypes(k)
  const types = (all.includes('genome') ? all.filter((t) => t !== 'matrix') : all).filter(
    (t) => !(k.fewCells && t === 'embedding'),
  )
  const panes = (types.length ? types : (['matrix'] as PaneType[])).map((t, i) => pane(`P${i + 1}`, t))
  const ws: WorkspaceState = {
    layout: 'grid',
    panes,
    activePane: panes[0].id,
    maximized: null,
  }
  if (panes.length > 1 && panes[0].type === '3d') {
    const { cols, rows } = gridShape(panes.length)
    ws.gridCols = firstLarger(cols, MAIN_3D.col)
    ws.gridRows = firstLarger(rows, MAIN_3D.row)
  }
  ws.basis = paneSignature(ws)
  return ws
}

/** A saved layout that still has the views of the default it came from, when the default is now another: the new
 *  default replaces it (its pane settings were not a choice of views).  Layouts saved before `basis` are kept. */
export function followsNewDefault(saved: WorkspaceState, fresh: WorkspaceState): boolean {
  return saved.basis !== undefined && paneSignature(saved) === saved.basis && saved.basis !== fresh.basis
}

/** Panes of `types` in a grid (or `layout`). */
export function workspaceOf(types: PaneType[], layout: WsLayout = 'grid'): WorkspaceState {
  const panes = types.map((t, i) => pane(`P${i + 1}`, t))
  return { layout, panes, activePane: panes[0].id, maximized: null }
}

/** Columns × rows of the grid layout for `n` panes (⌈√n⌉ columns). */
export function gridShape(n: number): { cols: number; rows: number } {
  const cols = Math.max(1, Math.ceil(Math.sqrt(n)))
  return { cols, rows: Math.max(1, Math.ceil(n / cols)) }
}

/** Column / row fractions of the grid (equal when unset or saved for another shape). */
export function gridSizes(ws: WorkspaceState): { cols: number[]; rows: number[] } {
  const { cols, rows } = gridShape(ws.panes.length)
  return { cols: normalizeSizes(ws.gridCols ?? [], cols), rows: normalizeSizes(ws.gridRows ?? [], rows) }
}

/** Columns pane `i` of `n` spans: the last pane fills the rest of an incomplete last row. */
export function gridSpan(i: number, n: number): number {
  const { cols, rows } = gridShape(n)
  return i === n - 1 ? cols * rows - n + 1 : 1
}

/** Drag the grid boundary after column / row `index` to `frac` of the grid. */
export function moveGridSplitter(ws: WorkspaceState, axis: 'cols' | 'rows', index: number, frac: number): WorkspaceState {
  const g = gridSizes(ws)
  const s = movePair(g[axis], index, frac)
  if (!s) return ws
  return axis === 'cols' ? { ...ws, gridCols: s, gridRows: g.rows } : { ...ws, gridCols: g.cols, gridRows: s }
}

/** Fractions with the boundary after `index` moved to `frac` (only the two neighbours change). */
function movePair(sizes: number[], index: number, frac: number): number[] | null {
  const s = [...sizes]
  if (index < 0 || index >= s.length - 1) return null
  const before = s.slice(0, index).reduce((a, b) => a + b, 0)
  const pair = s[index] + s[index + 1]
  const a = Math.min(pair - MIN_FRAC, Math.max(MIN_FRAC, frac - before))
  s[index] = a
  s[index + 1] = pair - a
  return s
}

/** Pane types of a workspace, in order — to compare layouts. */
export const paneSignature = (ws: WorkspaceState) => ws.panes.map((p) => p.type).join(',')

/** Preferred default embedding: UMAP, then t-SNE, then PCA, then the first
 *  one — within a method RNA first, then published, then other modalities. */
export function defaultEmbeddingKey(list: EmbeddingInfo[]): string | null {
  const pref = ['RNA', 'Published']
  const rank = (e: EmbeddingInfo) => (pref.includes(e.modality ?? '') ? pref.indexOf(e.modality!) : pref.length)
  for (const m of ['umap', 'tsne', 'pca']) {
    const e = list.filter((x) => x.method === m).sort((a, b) => rank(a) - rank(b))[0]
    if (e) return e.key
  }
  return list[0]?.key ?? null
}

/** Clamp every fraction to ≥ MIN_FRAC and rescale to sum 1 (length = n). */
export function normalizeSizes(sizes: number[], n: number): number[] {
  if (n <= 0) return []
  let s = sizes.length === n && sizes.every((x) => Number.isFinite(x) && x > 0) ? [...sizes] : Array(n).fill(1 / n)
  const total = s.reduce((a, b) => a + b, 0)
  s = s.map((x) => x / total)
  if (n * MIN_FRAC >= 1) return Array(n).fill(1 / n)
  // raise the small ones to MIN_FRAC, take the difference from the others
  for (let iter = 0; iter < 4; iter++) {
    const low = s.map((x) => x < MIN_FRAC)
    const deficit = s.reduce((a, x, i) => a + (low[i] ? MIN_FRAC - x : 0), 0)
    if (deficit <= 1e-12) break
    const spare = s.reduce((a, x, i) => a + (low[i] ? 0 : x - MIN_FRAC), 0)
    s = s.map((x, i) => (low[i] ? MIN_FRAC : x - ((x - MIN_FRAC) / spare) * deficit))
  }
  return s
}

function nextId(ws: WorkspaceState): string {
  const used = new Set(ws.panes.map((p) => p.id))
  let i = ws.panes.length + 1
  while (used.has(`P${i}`)) i++
  return `P${i}`
}

export function addPane(ws: WorkspaceState, type: PaneType, opts: Partial<Omit<Pane, 'id' | 'type'>> = {}): WorkspaceState {
  const id = nextId(ws)
  return { ...ws, panes: [...ws.panes, { ...pane(id, type), ...opts }], activePane: id, maximized: null }
}

/** Open `cell` in a new view of `type` pinned to it. */
export function addPinnedPane(ws: WorkspaceState, type: PaneType, cell: string): WorkspaceState {
  return addScopedPane(ws, type, { kind: 'cell', cell })
}

/** Open one trace of `cell` in a new 3-D view pinned to it. */
export function addTracePane(ws: WorkspaceState, cell: string | null, trace: string): WorkspaceState {
  const next = cell !== null ? addScopedPane(ws, '3d', { kind: 'cell', cell }) : addPane(ws, '3d')
  const id = next.activePane
  return { ...next, panes: next.panes.map((p) => (p.id === id ? { ...p, trace } : p)) }
}

/** Open a new view of `type` showing a group. */
export function addGroupPane(ws: WorkspaceState, type: PaneType, group: string): WorkspaceState {
  return addScopedPane(ws, type, { kind: 'group', group })
}

function addScopedPane(ws: WorkspaceState, type: PaneType, scope: ScopeSpec): WorkspaceState {
  return addPane(ws, type, { scope })
}

/** Set a pane's cells setting. */
export function setPaneScope(ws: WorkspaceState, id: string, scope: ScopeSpec): WorkspaceState {
  return updatePane(ws, id, { scope })
}

/** A pane's cells setting (absent = follow the focus). */
export const paneSpec = (pane: Pick<Pane, 'scope'> | undefined): ScopeSpec => pane?.scope ?? FOCUS

/** The cell a pane is pinned to, if any. */
export const pinnedCell = (pane: Pick<Pane, 'scope'> | undefined): string | null => (pane?.scope?.kind === 'cell' ? pane.scope.cell : null)

/** The group a pane is fixed to, if any. */
export const pinnedGroup = (pane: Pick<Pane, 'scope'> | undefined): string | null => (pane?.scope?.kind === 'group' ? pane.scope.group : null)

/**
 * Forget a deleted group everywhere: pane settings (→ follow focus), stats
 * overlays and genome row settings (→ same as view).  Same object when
 * nothing refers to it.
 */
export function dropGroupScope(ws: WorkspaceState, group: string): WorkspaceState {
  let changed = false
  const isIt = (s: { kind: string; group?: string } | undefined) => s?.kind === 'group' && s.group === group
  const panes = ws.panes.map((p) => {
    let q = p
    if (isIt(q.scope)) q = { ...q, scope: FOCUS }
    if (q.compareGroups?.includes(group)) q = { ...q, compareGroups: q.compareGroups.filter((g) => g !== group) }
    if (q.genomeRows && Object.values(q.genomeRows).some((rows) => rows.some((r) => isIt(r.scope)))) {
      const byDs: Record<string, GenomeRow[]> = {}
      for (const [k, rows] of Object.entries(q.genomeRows)) byDs[k] = rows.map((r) => (isIt(r.scope) ? { ...r, scope: { kind: 'view' as const } } : r))
      q = { ...q, genomeRows: byDs }
    }
    if (q !== p) changed = true
    return q
  })
  return changed ? { ...ws, panes } : ws
}

/** The active pane (falls back to the first). */
export function activePaneOf(ws: WorkspaceState): Pane | undefined {
  return ws.panes.find((p) => p.id === ws.activePane) ?? ws.panes[0]
}

/**
 * Whether the 3-D-only side panels (layers, subsets, 3-D style, chromosome
 * legend, point sets) apply: only while a 3-D pane is the active one.
 */
export function show3dPanels(ws: WorkspaceState): boolean {
  return activePaneOf(ws)?.type === '3d'
}

/**
 * Drop pane-level group scopes (the pane's group, Stats overlays) that the
 * active dataset cannot resolve, e.g. a lasso group of another dataset
 * after switching; genome rows are kept per dataset and left alone.
 * Same object when nothing changes.
 */
export function dropUnknownGroups(ws: WorkspaceState, known: (ref: string) => boolean): WorkspaceState {
  const g = pinnedGroup
  const bad = (p: Pane) => (g(p) !== null && !known(g(p)!)) || (p.compareGroups ?? []).some((x) => !known(x))
  if (!ws.panes.some(bad)) return ws
  return {
    ...ws,
    panes: ws.panes.map((p) =>
      bad(p) ? { ...p, scope: g(p) !== null && !known(g(p)!) ? FOCUS : p.scope, compareGroups: (p.compareGroups ?? []).filter(known) } : p,
    ),
  }
}

/** Unpin panes whose cell is not among `known` (e.g. after switching dataset); same object when nothing changes. */
export function dropUnknownPins(ws: WorkspaceState, known: ReadonlySet<string>): WorkspaceState {
  const bad = (p: Pane) => pinnedCell(p) !== null && !known.has(pinnedCell(p)!)
  if (!ws.panes.some(bad)) return ws
  return { ...ws, panes: ws.panes.map((p) => (bad(p) ? { ...p, scope: FOCUS } : p)) }
}

export function removePane(ws: WorkspaceState, id: string): WorkspaceState {
  const i = ws.panes.findIndex((p) => p.id === id)
  if (i < 0 || ws.panes.length <= 1) return ws
  const panes = ws.panes.filter((p) => p.id !== id)
  const activePane = ws.activePane === id ? panes[Math.max(0, i - 1)].id : ws.activePane
  return { ...ws, panes, activePane, maximized: ws.maximized === id ? null : ws.maximized }
}

export function updatePane(ws: WorkspaceState, id: string, patch: Partial<Omit<Pane, 'id'>>): WorkspaceState {
  return { ...ws, panes: ws.panes.map((p) => (p.id === id ? { ...p, ...patch } : p)) }
}

/** Change a pane's view type; the pane keeps its id and place. */
export function retypePane(ws: WorkspaceState, id: string, type: PaneType): WorkspaceState {
  return updatePane(ws, id, { type })
}

export function setLayout(ws: WorkspaceState, layout: WsLayout): WorkspaceState {
  return { ...ws, layout, maximized: null }
}

/** Pane fields of layouts saved before the explicit cells setting. */
interface LegacyPane {
  cell?: unknown
  group?: unknown
  followFocus?: unknown
}

/**
 * A pane's cells setting from a persisted pane.  Older layouts had a pinned
 * `cell`, a `group`, and a "focused cell only" flag (`followFocus`):
 * group → that group; matrix with the flag off → all cells; cell → that
 * cell; otherwise follow the focus.
 */
export function migratePaneScope(p: Partial<Pane> & LegacyPane): ScopeSpec {
  const spec = parseScopeSpec(p.scope)
  if (spec && spec.kind !== 'view') return spec
  if (typeof p.group === 'string' && p.group) return { kind: 'group', group: p.group }
  if (p.type === 'matrix' && p.followFocus === false) return { kind: 'all' }
  if (typeof p.cell === 'string' && p.cell) return { kind: 'cell', cell: p.cell }
  return FOCUS
}

/** Keep only well-formed pane options from a persisted pane (migrating old settings). */
function parseOptions(p: Partial<Pane> & LegacyPane): PaneOptions & { scope?: ScopeSpec } {
  const o: PaneOptions & { scope?: ScopeSpec } = {}
  const scope = migratePaneScope(p)
  if (scope.kind !== 'focus') o.scope = scope
  if (Array.isArray(p.compareGroups) && p.compareGroups.every((g) => typeof g === 'string')) o.compareGroups = [...p.compareGroups]
  const agg = p.agg === 'mean' || p.agg === 'median' || p.agg === 'max' ? p.agg : undefined
  if (agg) o.agg = agg // default of track rows without their own (e.g. default rows)
  if (p.genomeRows && typeof p.genomeRows === 'object' && !Array.isArray(p.genomeRows)) {
    const byDs: Record<string, GenomeRow[]> = {}
    for (const [k, v] of Object.entries(p.genomeRows)) {
      const rows = parseRows(v)
      // the old pane-level "cell only" box and track aggregate move onto the rows
      if (rows) byDs[k] = migrateRows(rows, v, { tracksCellOnly: typeof p.followFocus === 'boolean' ? p.followFocus : undefined, agg })
    }
    if (Object.keys(byDs).length) o.genomeRows = byDs
  }
  if (Array.isArray(p.tracks) && p.tracks.every((t) => typeof t === 'string')) o.tracks = p.tracks
  if (typeof p.source === 'string') o.source = p.source
  if (typeof p.balance === 'boolean') o.balance = p.balance
  if (typeof p.resolution === 'number' && p.resolution > 0) o.resolution = p.resolution
  if (p.stat === 'median' || p.stat === 'mean' || p.stat === 'contact') o.stat = p.stat
  if (typeof p.threshold === 'number' && p.threshold > 0) o.threshold = p.threshold
  if (p.statsKind === 'rg' || p.statsKind === 'scaling' || p.statsKind === 'ps' || p.statsKind === 'hist' || p.statsKind === 'scatter') o.statsKind = p.statsKind
  if (typeof p.fieldX === 'string') o.fieldX = p.fieldX
  if (typeof p.fieldY === 'string') o.fieldY = p.fieldY
  if (p.chromScope === 'all' || p.chromScope === 'locus' || p.chromScope === 'window') o.chromScope = p.chromScope
  if (p.rgUnit === 'trace' || p.rgUnit === 'cell') o.rgUnit = p.rgUnit
  if (typeof p.explode === 'number' && p.explode > 0 && p.explode <= MAX_EXPLODE) o.explode = p.explode
  const color = parseColorScale(p.color)
  if (color) o.color = color
  const embStyle = parseEmbStyle(p.embStyle)
  if (embStyle) o.embStyle = embStyle
  if (typeof p.spatialKey === 'string') o.spatialKey = p.spatialKey
  if (typeof p.region === 'string') o.region = p.region
  if (typeof p.imageOpacity === 'number' && p.imageOpacity >= 0 && p.imageOpacity <= 1) o.imageOpacity = p.imageOpacity
  if (typeof p.scaleGroup === 'string' && p.scaleGroup.trim()) o.scaleGroup = p.scaleGroup.trim()
  if (typeof p.artifactId === 'string' && p.artifactId) o.artifactId = p.artifactId
  if (typeof p.customTitle === 'string' && p.customTitle) o.customTitle = p.customTitle
  if (typeof p.customSpecDatasetId === 'string' && p.customSpecDatasetId) o.customSpecDatasetId = p.customSpecDatasetId
  if (p.customSpec && typeof p.customSpec === 'object' && !Array.isArray(p.customSpec)) {
    try {
      if (JSON.stringify(p.customSpec).length <= 16_384) o.customSpec = p.customSpec
    } catch {
      /* unserializable spec omitted from persisted workspace */
    }
  }
  if (p.compareMode === 'single' || p.compareMode === 'split' || p.compareMode === 'swipe' || p.compareMode === 'blend') o.compareMode = p.compareMode
  if (typeof p.swipe === 'number' && p.swipe >= 0 && p.swipe <= 1) o.swipe = p.swipe
  if (typeof p.blendOpacity === 'number' && p.blendOpacity >= 0 && p.blendOpacity <= 1) o.blendOpacity = p.blendOpacity
  if (typeof p.syncLocus === 'boolean') o.syncLocus = p.syncLocus
  if (typeof p.syncSelection === 'boolean') o.syncSelection = p.syncSelection
  if (typeof p.trace === 'string' && p.trace) o.trace = p.trace
  if (Array.isArray(p.hiddenLayers) && p.hiddenLayers.every((x) => typeof x === 'string') && p.hiddenLayers.length) o.hiddenLayers = [...p.hiddenLayers]
  const layerStyles = parseLayerStyles(p.layerStyles)
  if (layerStyles) o.layerStyles = layerStyles
  return o
}

/** Well-formed style changes of a saved 3-D pane (per layer name); undefined when none. */
export function parseLayerStyles(raw: unknown): Record<string, Partial<LayerStyle>> | undefined {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return undefined
  const out: Record<string, Partial<LayerStyle>> = {}
  for (const [name, v] of Object.entries(raw as Record<string, unknown>)) {
    if (!v || typeof v !== 'object') continue
    const x = v as Record<string, unknown>
    const st: Partial<LayerStyle> = {}
    if (x.mode === 'line' || x.mode === 'tube' || x.mode === 'points') st.mode = x.mode
    if (['rainbow', 'custom', 'trace', 'cell', 'field'].includes(x.colorMode as string)) st.colorMode = x.colorMode as LayerStyle['colorMode']
    if (typeof x.color === 'string' && /^#[0-9a-f]{6}$/i.test(x.color)) st.color = x.color
    if (typeof x.opacity === 'number' && x.opacity > 0 && x.opacity <= 1) st.opacity = x.opacity
    if (typeof x.lineWidth === 'number' && x.lineWidth > 0) st.lineWidth = x.lineWidth
    if (x.tubeRadius === null || (typeof x.tubeRadius === 'number' && x.tubeRadius > 0)) st.tubeRadius = x.tubeRadius as number | null
    if (typeof x.pointSize === 'number' && x.pointSize > 0) st.pointSize = x.pointSize
    if (typeof x.highQuality === 'boolean') st.highQuality = x.highQuality
    if (x.pointShape === 'sphere' || x.pointShape === 'disc' || x.pointShape === 'square') st.pointShape = x.pointShape
    if (typeof x.pointScale === 'boolean') st.pointScale = x.pointScale
    if (Object.keys(st).length) out[name] = st
  }
  return Object.keys(out).length ? out : undefined
}

/** A layer's style as a 3-D view draws it: the layer's own, with the view's changes on top. */
export function effectiveStyle(layer: Pick<Layer, 'name' | 'style'>, pane?: Pick<Pane, 'layerStyles'> | null): LayerStyle {
  const own = pane?.layerStyles?.[layer.name]
  return own ? { ...layer.style, ...own } : layer.style
}

/** A layer belongs to this 3-D view: shared (no owner) or made in it. */
export const layerInPane = (layer: Pick<Layer, 'paneId'>, pane: Pick<Pane, 'id'> | null | undefined) => !layer.paneId || layer.paneId === pane?.id

/** A layer is drawn in this 3-D view: it belongs there and the view doesn't hide it. */
export const layerShownIn = (layer: Pick<Layer, 'paneId' | 'name'>, pane: Pick<Pane, 'id' | 'hiddenLayers'> | null | undefined) =>
  layerInPane(layer, pane) && !pane?.hiddenLayers?.includes(layer.name)

/** Show / hide a layer in one 3-D view only. */
export function toggleLayerInPane(ws: WorkspaceState, paneId: string, layerName: string): WorkspaceState {
  return {
    ...ws,
    panes: ws.panes.map((p) => {
      if (p.id !== paneId) return p
      const hidden = p.hiddenLayers ?? []
      const next = hidden.includes(layerName) ? hidden.filter((n) => n !== layerName) : [...hidden, layerName]
      return { ...p, hiddenLayers: next.length ? next : undefined }
    }),
  }
}

/** Change a layer's style in one 3-D view only. */
export function setPaneLayerStyle(ws: WorkspaceState, paneId: string, layerName: string, patch: Partial<LayerStyle>): WorkspaceState {
  return {
    ...ws,
    panes: ws.panes.map((p) => (p.id === paneId ? { ...p, layerStyles: { ...p.layerStyles, [layerName]: { ...p.layerStyles?.[layerName], ...patch } } } : p)),
  }
}

/** Parse a persisted workspace; anything malformed → null (caller uses a default). */
/** Saved layouts per dataset name; entries that don't parse are dropped. */
export function parseWorkspaces(raw: unknown): Record<string, WorkspaceState> {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {}
  const out: Record<string, WorkspaceState> = {}
  for (const [name, w] of Object.entries(raw)) {
    const ws = parseWorkspace(w)
    if (ws) out[name] = ws
  }
  return out
}

export function parseWorkspace(raw: unknown): WorkspaceState | null {
  if (!raw || typeof raw !== 'object') return null
  const w = raw as Partial<WorkspaceState>
  // layouts saved with the former 'columns' / 'rows' open as a grid
  const saved = w.layout as unknown
  const layout: WsLayout | null = saved === 'tabs' || saved === 'grid' ? saved : saved === 'columns' || saved === 'rows' ? 'grid' : null
  if (!layout || !Array.isArray(w.panes) || !w.panes.length) return null
  const panes: Pane[] = []
  for (const raw of w.panes) {
    // saved before the combined view: a 'tracks' pane opens as a genome pane
    const p = raw && (raw.type as string) === 'tracks' ? { ...raw, type: 'genome' as PaneType } : raw
    if (!p || typeof p.id !== 'string' || !PANE_TYPES.includes(p.type)) return null
    const dims: [number, number] =
      Array.isArray(p.dims) && p.dims.length === 2 && p.dims.every((d) => Number.isInteger(d) && d >= 0) ? [p.dims[0], p.dims[1]] : [0, 1]
    panes.push({ ...parseOptions(p), id: p.id, type: p.type, embeddingKey: typeof p.embeddingKey === 'string' ? p.embeddingKey : null, dims })
  }
  if (new Set(panes.map((p) => p.id)).size !== panes.length) return null
  const activePane = panes.some((p) => p.id === w.activePane) ? (w.activePane as string) : panes[0].id
  const maximized = panes.some((p) => p.id === w.maximized) ? (w.maximized as string) : null
  const fracs = (v: unknown) => (Array.isArray(v) && v.length && v.every((x) => Number.isFinite(x) && x > 0) ? { v: v as number[] } : null)
  const gc = fracs(w.gridCols)
  const gr = fracs(w.gridRows)
  return {
    layout,
    panes,
    activePane,
    maximized,
    ...(gc ? { gridCols: gc.v } : {}),
    ...(gr ? { gridRows: gr.v } : {}),
    ...(typeof w.basis === 'string' ? { basis: w.basis } : {}),
  }
}

/**
 * Workspace-level keyboard shortcuts (registered once, not per pane):
 * ←/↑ previous cell, →/↓ next cell, Esc clears the pick, then the focus.
 * Returns true when the key was handled.
 */
export function handleWorkspaceKey(
  e: Pick<KeyboardEvent, 'key' | 'target'>,
  actions: { hasPick: boolean; clearPick(): void; clearFocus(): void; step(delta: number): void },
): boolean {
  const tag = (e.target as HTMLElement | null)?.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return false
  if (e.key === 'Escape') {
    if (actions.hasPick) actions.clearPick()
    else actions.clearFocus()
    return true
  }
  if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
    actions.step(1)
    return true
  }
  if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
    actions.step(-1)
    return true
  }
  return false
}

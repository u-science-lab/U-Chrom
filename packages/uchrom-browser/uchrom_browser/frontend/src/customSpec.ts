/**
 * Pure specification types, sanitization, and primary-key binding helpers for
 * `'custom'` panes (Vega-Lite declarative plots, image comparisons, and
 * sandboxed HTML micro-apps).  Zero DOM or Vega runtime imports.
 */

import DOMPurify from 'dompurify'

export type CompareMode = 'single' | 'split' | 'swipe' | 'blend'

export interface CustomBindings {
  cellField?: string
  groupField?: string
  chromField?: string
  startField?: string
  endField?: string
  locusAxis?: 'x' | 'y' | null
}

export interface VegaLiteCustomSpec {
  kind: 'vega-lite'
  title?: string
  spec?: Record<string, unknown>
  /** optional shorthand when spec already sits at top level */
  [k: string]: unknown
  bindings?: CustomBindings
}

export interface ImageCompareSide {
  src?: string
  svg?: string
  label?: string
}

export interface ImageCompareCustomSpec {
  kind: 'image_compare'
  title?: string
  primary: ImageCompareSide
  secondary?: ImageCompareSide
  mode?: CompareMode
  swipe?: number
  opacity?: number
  locusBounds?: { chrom: string; start: number; end: number }
}

export interface SandboxHtmlCustomSpec {
  kind: 'sandbox_html'
  title?: string
  html: string
  height?: number
}

export interface WorkbenchMetric {
  label: string
  value: unknown
  unit?: string
  delta?: unknown
  hint?: string
}

export interface WorkbenchSliderControl {
  key: string
  label: string
  kind: 'slider' | 'number'
  min: number
  max: number
  step?: number
  default?: number
  previewField?: string
  previewOp?: '>=' | '<=' | '=='
}

export interface WorkbenchBooleanControl {
  key: string
  label: string
  kind: 'boolean'
  default?: boolean
  previewField?: string
  previewOp?: '>=' | '<=' | '=='
}

export interface WorkbenchSelectOption {
  label: string
  value: string
}

export interface WorkbenchSelectControl {
  key: string
  label: string
  kind: 'select'
  options: WorkbenchSelectOption[]
  default?: string
  previewField?: string
  previewOp?: '>=' | '<=' | '=='
}

export type WorkbenchControl = WorkbenchSliderControl | WorkbenchBooleanControl | WorkbenchSelectControl

export interface WorkbenchCandidate {
  id: string
  label: string
  chrom?: string
  start?: number
  end?: number
  chrom2?: string
  start2?: number
  end2?: number
  cell_id?: string
  cells?: string[]
  space?: string
  metrics?: Record<string, unknown>
}

export interface WorkbenchAction {
  id: string
  label: string
  variant?: 'primary' | 'default'
  payload?: Record<string, unknown>
}

export interface WorkbenchCustomSpec {
  kind: 'workbench'
  title?: string
  subtitle?: string
  metrics?: WorkbenchMetric[]
  controls?: WorkbenchControl[]
  initialState?: Record<string, unknown>
  plot?: VegaLiteCustomSpec
  candidates?: WorkbenchCandidate[]
  actions?: WorkbenchAction[]
}

export type CustomViewSpec = VegaLiteCustomSpec | ImageCompareCustomSpec | SandboxHtmlCustomSpec | WorkbenchCustomSpec

export const MAX_WORKBENCH_METRICS = 12
export const MAX_WORKBENCH_CONTROLS = 24
export const MAX_WORKBENCH_CANDIDATES = 500
export const MAX_WORKBENCH_ACTIONS = 12
export const MAX_CUSTOM_STATE_BYTES = 64 * 1024
const DANGEROUS_KEYS = new Set(['__proto__', 'constructor', 'prototype'])

function validateJson(value: unknown, ancestors: Set<object>): void {
  if (value === null || typeof value === 'string' || typeof value === 'boolean') return
  if (typeof value === 'number' && Number.isFinite(value)) return
  if (typeof value === 'number') throw new Error('JSON values must contain only finite numbers')
  if (typeof value !== 'object') throw new Error('value must be JSON serializable')
  const proto = Object.getPrototypeOf(value)
  if (!Array.isArray(value) && proto !== Object.prototype && proto !== null) throw new Error('expected a plain JSON object')
  if (ancestors.has(value)) throw new Error('JSON values cannot be cyclic')
  ancestors.add(value)
  for (const [key, item] of Object.entries(value)) {
    if (DANGEROUS_KEYS.has(key)) throw new Error(`unsafe object key: ${key}`)
    validateJson(item, ancestors)
  }
  ancestors.delete(value)
}

/** Recursively reject prototype-pollution keys and values outside the JSON data model. */
export function assertSafeKeys(value: unknown): void {
  validateJson(value, new Set())
}

export function sanitizeJsonValue<T>(value: T): T {
  assertSafeKeys(value)
  return JSON.parse(JSON.stringify(value)) as T
}

export function parseCustomState(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('custom state must be an object')
  const state = sanitizeJsonValue(value as Record<string, unknown>)
  assertJsonSize(state)
  return state
}

/** Check the UTF-8 JSON size of a state payload. */
export function assertJsonSize(value: unknown, maxBytes = MAX_CUSTOM_STATE_BYTES, label = 'state'): void {
  const encoded = JSON.stringify(value)
  if (encoded === undefined) throw new Error(`${label} must be JSON serializable`)
  const bytes = new TextEncoder().encode(encoded).byteLength
  if (bytes > maxBytes) throw new Error(`${label} exceeds ${maxBytes} bytes`)
}

/** Normalize a workbench control or state key into a safe Vega signal suffix. */
export function sanitizeWorkbenchSignalKey(key: string): string {
  const clean = key.trim().replace(/[^a-zA-Z0-9_]/g, '_')
  if (!clean || DANGEROUS_KEYS.has(clean)) throw new Error(`unsafe control key: ${key}`)
  return clean
}

function requiredText(value: unknown, name: string): string {
  if (typeof value !== 'string' || !value.trim()) throw new Error(`${name} must be a non-empty string`)
  return value
}

function optionalFinite(value: unknown, name: string): number | undefined {
  if (value === undefined) return undefined
  if (typeof value !== 'number' || !Number.isFinite(value)) throw new Error(`${name} must be finite`)
  return value
}

function parseWorkbenchControl(raw: unknown, index: number): WorkbenchControl {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw new Error(`controls[${index}] must be an object`)
  const obj = raw as Record<string, unknown>
  const key = requiredText(obj.key, `controls[${index}].key`)
  if (DANGEROUS_KEYS.has(key)) throw new Error(`unsafe control key: ${key}`)
  const label = requiredText(obj.label, `controls[${index}].label`)
  const kind = obj.kind
  const previewField = obj.previewField === undefined ? undefined : requiredText(obj.previewField, `controls[${index}].previewField`)
  const previewOp = obj.previewOp === undefined ? undefined : obj.previewOp
  if (previewOp !== undefined && previewOp !== '>=' && previewOp !== '<=' && previewOp !== '==') {
    throw new Error(`controls[${index}].previewOp is invalid`)
  }
  if (kind === 'slider' || kind === 'number') {
    const min = optionalFinite(obj.min, `controls[${index}].min`)
    const max = optionalFinite(obj.max, `controls[${index}].max`)
    if (min === undefined || max === undefined || min > max) throw new Error(`controls[${index}] requires finite min <= max`)
    const step = optionalFinite(obj.step, `controls[${index}].step`)
    if (step !== undefined && step <= 0) throw new Error(`controls[${index}].step must be greater than zero`)
    const def = optionalFinite(obj.default, `controls[${index}].default`)
    if (def !== undefined && (def < min || def > max)) throw new Error(`controls[${index}].default must be within min and max`)
    return { key, label, kind, min, max, ...(step === undefined ? {} : { step }), ...(def === undefined ? {} : { default: def }), ...(previewField ? { previewField } : {}), ...(previewOp ? { previewOp } : {}) }
  }
  if (kind === 'boolean') {
    if (obj.default !== undefined && typeof obj.default !== 'boolean') throw new Error(`controls[${index}].default must be boolean`)
    return { key, label, kind, ...(obj.default === undefined ? {} : { default: obj.default }), ...(previewField ? { previewField } : {}), ...(previewOp ? { previewOp } : {}) }
  }
  if (kind === 'select') {
    if (!Array.isArray(obj.options) || obj.options.length === 0) throw new Error(`controls[${index}].options must be non-empty`)
    const options = obj.options.map((option, optionIndex) => {
      if (!option || typeof option !== 'object' || Array.isArray(option)) throw new Error(`controls[${index}].options[${optionIndex}] must be an object`)
      const o = option as Record<string, unknown>
      if (typeof o.value !== 'string') throw new Error(`controls[${index}].options[${optionIndex}].value must be a string`)
      return { label: requiredText(o.label, `controls[${index}].options[${optionIndex}].label`), value: o.value }
    })
    if (obj.default !== undefined && typeof obj.default !== 'string') throw new Error(`controls[${index}].default must be a string`)
    if (typeof obj.default === 'string' && !options.some((option) => option.value === obj.default)) throw new Error(`controls[${index}].default is not an option value`)
    return { key, label, kind, options, ...(obj.default === undefined ? {} : { default: obj.default }), ...(previewField ? { previewField } : {}), ...(previewOp ? { previewOp } : {}) }
  }
  throw new Error(`controls[${index}].kind is invalid`)
}

/** Replace NaN / ±Infinity recursively with null so Vega and JSON stay valid. */
export function sanitizeDataValues<T>(value: T): T {
  if (typeof value === 'number') {
    return (Number.isFinite(value) ? value : null) as unknown as T
  }
  if (Array.isArray(value)) {
    return value.map((v) => sanitizeDataValues(v)) as unknown as T
  }
  if (value && typeof value === 'object') {
    const out: Record<string, unknown> = {}
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      out[k] = sanitizeDataValues(v)
    }
    return out as T
  }
  return value
}

/** Reject remote http(s) URLs inside Vega data blocks (local relative API or inline values only). */
export function hasBlockedRemoteUrl(spec: Record<string, unknown>): boolean {
  const visit = (node: unknown): boolean => {
    if (!node || typeof node !== 'object') return false
    if (Array.isArray(node)) return node.some(visit)
    const obj = node as Record<string, unknown>
    if (typeof obj.url === 'string' && /^(https?:|\/\/|ftp:|file:)/i.test(obj.url.trim())) return true
    return Object.values(obj).some(visit)
  }
  return visit(spec.data) || (Array.isArray(spec.datasets) ? spec.datasets.some(visit) : visit(spec.datasets))
}

function decodeEntities(raw: string): string {
  return raw
    .replace(/&#x([0-9a-f]+);?/gi, (_, hex) => {
      const cp = parseInt(hex, 16)
      return Number.isFinite(cp) && cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : ''
    })
    .replace(/&#([0-9]+);?/g, (_, dec) => {
      const cp = parseInt(dec, 10)
      return Number.isFinite(cp) && cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : ''
    })
    .replace(/&(colon|tab|newline|amp|lt|gt|quot|apos);/gi, (m, name) => {
      const map: Record<string, string> = {
        colon: ':',
        tab: '\t',
        newline: '\n',
        amp: '&',
        lt: '<',
        gt: '>',
        quot: '"',
        apos: "'",
      }
      return map[name.toLowerCase()] ?? m
    })
}

function isSafeSvgUri(rawVal: string): boolean {
  const decoded = decodeEntities(rawVal)
  // Strip ASCII control characters and whitespace that browsers ignore inside scheme names.
  // eslint-disable-next-line no-control-regex
  const normalized = decoded.replace(/[\u0000-\u0020]+/g, '').toLowerCase()
  if (!normalized || normalized.startsWith('#')) return true
  if (/^data:image\/(png|jpeg|jpg|webp|svg\+xml);/i.test(normalized)) return true
  return false
}

function hasExternalCssUrl(rawCss: string): boolean {
  const val = decodeEntities(rawCss)
  if (/expression\s*\(|javascript:|vbscript:|@import/i.test(val)) return true
  const urls = val.matchAll(/url\s*\(\s*(?:"([^"]*)"|'([^']*)'|([^)]*))\s*\)/gi)
  for (const m of urls) {
    const target = (m[1] ?? m[2] ?? m[3] ?? '').trim()
    if (target && !target.startsWith('#')) return true
  }
  return false
}

/**
 * Sanitize inline SVG markup using upstream `DOMPurify` (`svg` + `svgFilters` profiles,
 * forbidding `<style>`, `<script>`, `<foreignObject>`, and external references) when a
 * DOM window is present, with strict local-only URI & presentation-attribute enforcement.
 */
export function sanitizeSvgMarkup(raw: string): string {
  let s = String(raw || '')
  // Strip <style> blocks upfront in all environments so CSS @import / url(...) cannot leak external requests.
  s = s.replace(/<style\b[\s\S]*?<\/style>/gi, '').replace(/<style\b[^>]*\/?>/gi, '')
  if (DOMPurify.isSupported) {
    s = DOMPurify.sanitize(s, {
      USE_PROFILES: { svg: true, svgFilters: true },
      FORBID_TAGS: ['style', 'script', 'foreignObject', 'iframe', 'object', 'embed', 'link', 'meta', 'base'],
      FORBID_ATTR: ['action', 'formaction'],
    })
  } else {
    s = s.replace(/<(script|foreignObject|iframe|object|embed|link|meta|base)[\s\S]*?(?:<\/\1>|\/?>)/gi, '')
    s = s.replace(/\son[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/gi, '')
  }
  s = s.replace(/<(animate|animateTransform|animateMotion|set)\b[^>]*\battributeName\s*=\s*(?:"[^"]*(?:href|src|on[a-z]+|style|fill|filter|mask|clip-path)[^"]*"|'[^']*(?:href|src|on[a-z]+|style|fill|filter|mask|clip-path)[^']*')[^>]*\/?>/gi, '')
  s = s.replace(/\s(href|xlink:href|src|action|formaction)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))/gi, (full, _attr, d, sq, uq) => {
    const val = d ?? sq ?? uq ?? ''
    return isSafeSvgUri(val) ? full : ''
  })
  s = s.replace(/\s(style|fill|stroke|filter|clip-path|mask|marker-start|marker-mid|marker-end|cursor)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))/gi, (full, _attr, d, sq, uq) => {
    const val = d ?? sq ?? uq ?? ''
    return hasExternalCssUrl(val) ? '' : full
  })
  return s || '<svg xmlns="http://www.w3.org/2000/svg"></svg>'
}

/** Normalize user / agent input into a typed CustomViewSpec (throws on invalid spec). */
export function parseCustomSpec(raw: unknown): CustomViewSpec {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    throw new Error('custom spec must be an object')
  }
  const obj = raw as Record<string, unknown>
  const kind = obj.kind ?? (obj.mark || obj.layer || obj.hconcat || obj.vconcat || obj.facet ? 'vega-lite' : undefined)
  if (kind === 'vega-lite') {
    const inner = obj.spec && typeof obj.spec === 'object' ? (obj.spec as Record<string, unknown>) : obj
    if (hasBlockedRemoteUrl(inner)) {
      throw new Error('remote http(s) URLs in Vega data are blocked for security; pass inline data.values instead')
    }
    return sanitizeDataValues({ ...obj, kind: 'vega-lite' }) as VegaLiteCustomSpec
  }
  if (kind === 'image_compare') {
    const p = obj.primary as ImageCompareSide | undefined
    if (!p || typeof p !== 'object' || (!p.src && !p.svg)) {
      throw new Error('image_compare spec requires primary.src or primary.svg')
    }
    const cleanSide = (side: ImageCompareSide | undefined): ImageCompareSide | undefined => {
      if (!side) return undefined
      const out: ImageCompareSide = { ...(side.label ? { label: String(side.label) } : {}) }
      if (typeof side.src === 'string' && side.src) {
        if (!/^(data:image\/(png|jpeg|jpg|webp|svg\+xml);|api\/|\/api\/)/i.test(side.src.trim())) {
          throw new Error('image_compare src must be a data:image/* URI or local /api/ path')
        }
        out.src = side.src
      }
      if (typeof side.svg === 'string' && side.svg) {
        out.svg = sanitizeSvgMarkup(side.svg)
      }
      return out
    }
    const mode = obj.mode === 'single' || obj.mode === 'split' || obj.mode === 'swipe' || obj.mode === 'blend' ? obj.mode : undefined
    return {
      kind: 'image_compare',
      ...(typeof obj.title === 'string' ? { title: obj.title } : {}),
      primary: cleanSide(p)!,
      ...(obj.secondary ? { secondary: cleanSide(obj.secondary as ImageCompareSide) } : {}),
      ...(mode ? { mode } : {}),
      ...(typeof obj.swipe === 'number' && Number.isFinite(obj.swipe) ? { swipe: Math.max(0, Math.min(1, obj.swipe)) } : {}),
      ...(typeof obj.opacity === 'number' && Number.isFinite(obj.opacity) ? { opacity: Math.max(0, Math.min(1, obj.opacity)) } : {}),
      ...(obj.locusBounds && typeof obj.locusBounds === 'object' ? { locusBounds: obj.locusBounds as ImageCompareCustomSpec['locusBounds'] } : {}),
    }
  }
  if (kind === 'sandbox_html') {
    if (typeof obj.html !== 'string' || !obj.html.trim()) {
      throw new Error('sandbox_html spec requires a non-empty html string')
    }
    return {
      kind: 'sandbox_html',
      ...(typeof obj.title === 'string' ? { title: obj.title } : {}),
      html: obj.html,
      ...(typeof obj.height === 'number' && obj.height > 0 ? { height: obj.height } : {}),
    }
  }
  if (kind === 'workbench') {
    assertSafeKeys(obj)
    if (obj.metrics !== undefined && (!Array.isArray(obj.metrics) || obj.metrics.length > MAX_WORKBENCH_METRICS)) throw new Error(`metrics must contain at most ${MAX_WORKBENCH_METRICS} items`)
    if (obj.controls !== undefined && (!Array.isArray(obj.controls) || obj.controls.length > MAX_WORKBENCH_CONTROLS)) throw new Error(`controls must contain at most ${MAX_WORKBENCH_CONTROLS} items`)
    if (obj.candidates !== undefined && (!Array.isArray(obj.candidates) || obj.candidates.length > MAX_WORKBENCH_CANDIDATES)) throw new Error(`candidates must contain at most ${MAX_WORKBENCH_CANDIDATES} items`)
    if (obj.actions !== undefined && (!Array.isArray(obj.actions) || obj.actions.length > MAX_WORKBENCH_ACTIONS)) throw new Error(`actions must contain at most ${MAX_WORKBENCH_ACTIONS} items`)
    const metrics = (obj.metrics as unknown[] | undefined)?.map((metric, index) => {
      if (!metric || typeof metric !== 'object' || Array.isArray(metric)) throw new Error(`metrics[${index}] must be an object`)
      const m = metric as Record<string, unknown>
      return { label: requiredText(m.label, `metrics[${index}].label`), value: sanitizeJsonValue(m.value), ...(m.unit === undefined ? {} : { unit: requiredText(m.unit, `metrics[${index}].unit`) }), ...(m.delta === undefined ? {} : { delta: sanitizeJsonValue(m.delta) }), ...(m.hint === undefined ? {} : { hint: requiredText(m.hint, `metrics[${index}].hint`) }) }
    })
    const controls = (obj.controls as unknown[] | undefined)?.map(parseWorkbenchControl)
    if (controls) {
      const seenSignals = new Set<string>()
      for (const control of controls) {
        const sig = sanitizeWorkbenchSignalKey(control.key)
        if (seenSignals.has(sig)) throw new Error(`duplicate sanitized control signal key: ${sig}`)
        seenSignals.add(sig)
      }
    }
    const candidates = (obj.candidates as unknown[] | undefined)?.map((candidate, index) => {
      if (!candidate || typeof candidate !== 'object' || Array.isArray(candidate)) throw new Error(`candidates[${index}] must be an object`)
      const c = candidate as Record<string, unknown>
      const out: WorkbenchCandidate = { id: requiredText(c.id, `candidates[${index}].id`), label: requiredText(c.label, `candidates[${index}].label`) }
      for (const key of ['chrom', 'chrom2', 'cell_id', 'space'] as const) if (c[key] !== undefined) out[key] = requiredText(c[key], `candidates[${index}].${key}`)
      for (const key of ['start', 'end', 'start2', 'end2'] as const) if (c[key] !== undefined) out[key] = optionalFinite(c[key], `candidates[${index}].${key}`)
      if (c.cells !== undefined) {
        if (!Array.isArray(c.cells) || c.cells.some((cell) => typeof cell !== 'string')) throw new Error(`candidates[${index}].cells must be strings`)
        out.cells = [...c.cells]
      }
      if (c.metrics !== undefined) {
        if (!c.metrics || typeof c.metrics !== 'object' || Array.isArray(c.metrics)) throw new Error(`candidates[${index}].metrics must be an object`)
        out.metrics = sanitizeJsonValue(c.metrics as Record<string, unknown>)
      }
      return out
    })
    const actions = (obj.actions as unknown[] | undefined)?.map((action, index): WorkbenchAction => {
      if (!action || typeof action !== 'object' || Array.isArray(action)) throw new Error(`actions[${index}] must be an object`)
      const a = action as Record<string, unknown>
      if (a.variant !== undefined && a.variant !== 'primary' && a.variant !== 'default') throw new Error(`actions[${index}].variant is invalid`)
      if (a.payload !== undefined && (!a.payload || typeof a.payload !== 'object' || Array.isArray(a.payload))) throw new Error(`actions[${index}].payload must be an object`)
      return { id: requiredText(a.id, `actions[${index}].id`), label: requiredText(a.label, `actions[${index}].label`), ...(a.variant === undefined ? {} : { variant: a.variant }), ...(a.payload === undefined ? {} : { payload: sanitizeJsonValue(a.payload as Record<string, unknown>) }) }
    })
    let plot: VegaLiteCustomSpec | undefined
    if (obj.plot !== undefined) {
      if (!obj.plot || typeof obj.plot !== 'object' || Array.isArray(obj.plot)) throw new Error('workbench.plot must be a Vega-Lite spec')
      const plotRaw = obj.plot as Record<string, unknown>
      const parsedPlot = parseCustomSpec(plotRaw.kind === undefined ? { kind: 'vega-lite', ...plotRaw } : plotRaw)
      if (parsedPlot.kind !== 'vega-lite') throw new Error('workbench.plot must be a Vega-Lite spec')
      plot = parsedPlot
    }
    const initialState = obj.initialState === undefined ? undefined : parseCustomState(obj.initialState)
    const spec: WorkbenchCustomSpec = {
      kind: 'workbench',
      ...(typeof obj.title === 'string' ? { title: obj.title } : {}),
      ...(typeof obj.subtitle === 'string' ? { subtitle: obj.subtitle } : {}),
      ...(metrics ? { metrics } : {}),
      ...(controls ? { controls } : {}),
      ...(initialState ? { initialState } : {}),
      ...(plot ? { plot } : {}),
      ...(candidates ? { candidates } : {}),
      ...(actions ? { actions } : {}),
    }
    extractWorkbenchInitialState(spec)
    return spec
  }
  throw new Error(`unsupported custom spec kind: ${String(kind)}`)
}

/** Initial state for a workbench, with explicit initialState values taking precedence. */
export function extractWorkbenchInitialState(spec: WorkbenchCustomSpec): Record<string, unknown> {
  const state: Record<string, unknown> = { ...(spec.initialState ?? {}) }
  const rawSignals = new Map<string, string>()
  for (const rawKey of [...(spec.controls ?? []).map((c) => c.key), ...Object.keys(state)]) {
    const sig = sanitizeWorkbenchSignalKey(rawKey)
    const prev = rawSignals.get(sig)
    if (prev !== undefined && prev !== rawKey) {
      throw new Error(`conflicting sanitized state signal key: ${rawKey} collides with ${prev}`)
    }
    rawSignals.set(sig, rawKey)
  }
  for (const control of spec.controls ?? []) {
    if (Object.hasOwn(state, control.key)) {
      const val = state[control.key]
      if (control.kind === 'slider' || control.kind === 'number') {
        if (typeof val !== 'number' || !Number.isFinite(val) || val < control.min || val > control.max) {
          throw new Error(`initialState.${control.key} must be a finite number between ${control.min} and ${control.max}`)
        }
      } else if (control.kind === 'boolean') {
        if (typeof val !== 'boolean') {
          throw new Error(`initialState.${control.key} must be a boolean`)
        }
      } else if (control.kind === 'select') {
        if (typeof val !== 'string' || !control.options.some((o) => o.value === val)) {
          throw new Error(`initialState.${control.key} is not an allowed option value`)
        }
      }
      continue
    }
    if (control.kind === 'boolean') state[control.key] = control.default ?? false
    else if (control.kind === 'select') state[control.key] = control.default ?? control.options[0].value
    else state[control.key] = control.default ?? control.min
  }
  return parseCustomState(state)
}

/** Extract primary keys (`cellIds` and `locus`) from a datum row or selection of rows. */
export function extractDatumBindings(
  rows: Record<string, unknown>[],
  bindings: CustomBindings = {},
): { cellIds: string[]; locus: { chrom: string; start: number; end: number } | null } {
  const cellKey = bindings.cellField ?? 'cell_id'
  const chromKey = bindings.chromField ?? 'chrom'
  const startKey = bindings.startField ?? 'start'
  const endKey = bindings.endField ?? 'end'

  const cellSet = new Set<string>()
  let chrom: string | null = null
  let minStart = Infinity
  let maxEnd = -Infinity

  for (const r of rows) {
    if (!r || typeof r !== 'object') continue
    const cid = r[cellKey]
    if (typeof cid === 'string' && cid) cellSet.add(cid)
    else if (typeof cid === 'number' && Number.isFinite(cid)) cellSet.add(String(cid))

    const ch = r[chromKey]
    const st = Number(r[startKey])
    const en = r[endKey] !== undefined && r[endKey] !== null ? Number(r[endKey]) : st + 1
    if (typeof ch === 'string' && ch && Number.isFinite(st)) {
      if (chrom === null) chrom = ch
      if (chrom === ch) {
        minStart = Math.min(minStart, st)
        maxEnd = Math.max(maxEnd, Number.isFinite(en) && en > st ? en : st + 1)
      }
    }
  }

  return {
    cellIds: [...cellSet],
    locus: chrom !== null && Number.isFinite(minStart) && Number.isFinite(maxEnd) ? { chrom, start: Math.round(minStart), end: Math.round(maxEnd) } : null,
  }
}

/** Build sandboxed srcDoc injecting the restricted `window.uchrom` postMessage bridge. */
export function buildSandboxSrcDoc(html: string, initialState: Record<string, unknown>): string {
  const state = sanitizeJsonValue(initialState)
  const encodedState = JSON.stringify(state).replace(/</g, '\\u003c')
  const bootstrap = `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:;">
<script>
(function(){
  var listeners = [];
  var latestState = ${encodedState};
  window.addEventListener('message', function(ev) {
    var d = ev && ev.data;
    if (ev.source !== window.parent || !d || d.source !== 'uchrom-host') return;
    if (d.type === 'state') {
      latestState = d.payload;
      listeners.forEach(function(fn) { try { fn(latestState); } catch (e) {} });
    }
  });
  function post(type, payload) {
    window.parent.postMessage({ source: 'uchrom-sandbox', type: type, payload: payload }, '*');
  }
  function onState(fn) {
    if (typeof fn !== 'function') return function() {};
    var listener = function(state) { fn(state); };
    listeners.push(listener);
    return function() { listeners = listeners.filter(function(item) { return item !== listener; }); };
  }
  window.uchrom = Object.freeze({
    getState: function() { return latestState; },
    onState: onState,
    onStateChange: onState,
    setState: function(patch) { post('set_state', patch); },
    emit: function(name, payload) { post('emit', { name: name, payload: payload === undefined ? null : payload }); },
    selectCells: function(cells, name) { post('select_cells', { cells: cells, name: name || null }); },
    focusCell: function(cell) { post('focus', { cell: cell || null }); },
    focus: function(opts) { post('focus', opts || {}); },
    setLocus: function(chrom, start, end) { post('set_locus', { chrom: chrom, start: start == null ? null : start, end: end == null ? null : end }); },
    annotate: function(pin) { post('annotate', pin || {}); }
  });
})();
</script>`
  const trimmed = html.replace(/^\s*<!doctype[^>]*>/i, '')
  return `<!doctype html><html><head><meta charset="utf-8">${bootstrap}</head>${trimmed}</html>`
}

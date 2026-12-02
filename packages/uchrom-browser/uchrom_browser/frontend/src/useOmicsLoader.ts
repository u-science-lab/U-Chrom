import { useEffect } from 'react'
import { fetchCellValues, fetchPointSet } from './api'
import { activeView, defaultCategoryField, fieldKey, getFieldLoadEpoch, useStore } from './store'
import type { CellValue } from './types'

const inFlightEpochs = new Map<string, number>()
const requestedPoints = new Set<string>()

function isKnownDatasetField(datasetId: string, field: string): boolean {
  const ds = useStore.getState().datasets.find((d) => d.id === datasetId)
  if (!ds) return false
  return ds.cell_fields === undefined || ds.cell_fields.some((f) => f.name === field)
}

/** Fetch a cell field's values into the store (discarding stale pre-invalidation responses). */
export function loadFieldValues(datasetId: string, field: string) {
  if (!isKnownDatasetField(datasetId, field)) return
  const key = fieldKey(datasetId, field)
  const epoch = getFieldLoadEpoch(key)
  if (inFlightEpochs.get(key) === epoch) return
  if (inFlightEpochs.get(key) === undefined && useStore.getState().cellValues[key]) return
  inFlightEpochs.set(key, epoch)
  fetchCellValues(datasetId, field)
    .then((r) => {
      if (getFieldLoadEpoch(key) !== epoch || !isKnownDatasetField(datasetId, field)) return
      const m = new Map<string, CellValue>()
      r.cell_ids.forEach((c, i) => m.set(String(c), r.values[i]))
      useStore.getState().setCellValues(datasetId, field, m)
    })
    .catch((e: Error) => {
      if (getFieldLoadEpoch(key) !== epoch || !isKnownDatasetField(datasetId, field)) return
      useStore.getState().setError(`Cannot load ${field}: ${e.message}`)
    })
    .finally(() => {
      if (inFlightEpochs.get(key) === epoch) inFlightEpochs.delete(key)
      if (getFieldLoadEpoch(key) !== epoch && isKnownDatasetField(datasetId, field)) {
        loadFieldValues(datasetId, field)
      }
    })
}

/**
 * Lazy loaders for the multi-omics layers: the overview field's per-cell
 * values (once per dataset+field, re-fetched on overlay invalidation) and every point set.
 */
export function useOmicsLoader() {
  const datasets = useStore((s) => s.datasets)
  const activeId = useStore((s) => s.activeDatasetId)
  const view = useStore(activeView)

  useEffect(() => {
    const { setPointSet, setError } = useStore.getState()
    for (const ds of datasets) {
      for (const info of ds.point_sets ?? []) {
        const key = `points\u0000${ds.id}\u0000${info.name}`
        if (requestedPoints.has(key)) continue
        requestedPoints.add(key)
        fetchPointSet(ds.id, info.name)
          .then((ps) => setPointSet(ds.id, ps))
          .catch((e: Error) => setError(`Cannot load point set ${info.name}: ${e.message}`))
      }
    }
  }, [datasets])

  // the overview field, plus the dataset's cell type (the cell list shows it)
  const typeField = useStore((s) => defaultCategoryField(s.datasets.find((d) => d.id === s.activeDatasetId))?.name ?? null)
  const overlayRev = useStore((s) => s.datasets.find((d) => d.id === s.activeDatasetId)?.overlay_revision ?? 0)
  const hasOverviewCache = useStore((s) => !!(activeId && view.cellField && s.cellValues[fieldKey(activeId, view.cellField)]))
  const hasTypeCache = useStore((s) => !!(activeId && typeField && s.cellValues[fieldKey(activeId, typeField)]))
  useEffect(() => {
    if (!activeId) return
    for (const field of new Set([view.cellField, typeField])) {
      if (field && isKnownDatasetField(activeId, field)) loadFieldValues(activeId, field)
    }
  }, [activeId, view.cellField, typeField, overlayRev, hasOverviewCache, hasTypeCache])
}

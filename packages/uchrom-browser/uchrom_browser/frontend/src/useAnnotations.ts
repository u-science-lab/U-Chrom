import { useMemo } from 'react'
import type { VisualAnnotation } from './annotations'
import { EMPTY_ANNOTATIONS, useStore } from './store'
import { triageItemToPreviewAnnotation } from './triage'

/**
 * Effective visual annotations for `datasetId`: canonical annotations stored on
 * the dataset plus the transient preview highlight of the active `triage` item
 * when paused on that dataset.
 */
export function useEffectiveAnnotations(datasetId: string | null | undefined): readonly VisualAnnotation[] {
  const saved = useStore((s) => (datasetId && s.annotations[datasetId]) || EMPTY_ANNOTATIONS)
  const intr = useStore((s) => s.activeInterrupt)
  const cursor = useStore((s) => s.triageIndex)
  return useMemo(() => {
    if (!datasetId) return EMPTY_ANNOTATIONS
    const isBound = intr?.kind === 'triage' && (!intr.dataset_id || intr.dataset_id === datasetId)
    const preview = isBound ? triageItemToPreviewAnnotation(intr.items[cursor], datasetId) : null
    return preview ? [...saved, preview] : saved
  }, [datasetId, saved, intr, cursor])
}

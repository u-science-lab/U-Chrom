import { useEffect } from 'react'
import { ensureActivePane, inspectorSections, paneTitle, type DatasetFacts } from '../inspector'
import { hasCoords, useStore } from '../store'
import { ChromLegend } from './ChromLegend'
import { EmbeddingControls } from './EmbeddingView'
import { FocusPanel } from './FocusPanel'
import { SpatialControls } from './SpatialView'
import { SideClose } from './SideClose'
import { GenomeInspector } from './GenomeView'
import { LayerPanel } from './LayerPanel'
import { MatrixControls } from './MatrixView'
import { OperationsPanel } from './OperationsPanel'
import { PointsPanel } from './PointsPanel'
import { ScopePicker } from './ScopePicker'
import { setPaneScope, layerInPane } from '../workspace'
import { StyleSection } from './PropertiesPanel'
import { StatsControls } from './StatsView'
import { CustomControls } from './CustomView'

/** What the active dataset offers, as plain facts for the section helpers. */
export function useDatasetFacts(): DatasetFacts | null {
  const ds = useStore((s) => s.datasets.find((d) => d.id === s.activeDatasetId))
  const nCells = useStore((s) => ((s.activeDatasetId && s.cells[s.activeDatasetId]) || []).length)
  if (!ds) return null
  return { hasCoords: hasCoords(ds), nCells, nChroms: ds.chroms.length, nPointSets: ds.point_sets?.length ?? 0 }
}

/**
 * Right side bar = inspector of the ACTIVE pane: its title, pin state and
 * the settings of that kind of view (3-D: layers, subsets, style,
 * chromosomes, points; Genome: rows; Matrix / Embedding / Stats: inputs).
 */
export function Inspector() {
  const ws = useStore((s) => s.workspace)
  const setWorkspace = useStore((s) => s.setWorkspace)
  const facts = useDatasetFacts()
  // the selected layer if it belongs to the active view (else the dataset's own layer)
  const layer = useStore((s) => {
    const active = s.workspace.panes.find((p) => p.id === s.workspace.activePane)
    const sel = s.layers.find((l) => l.id === s.selectedLayerId && l.datasetId === s.activeDatasetId)
    return sel && layerInPane(sel, active) ? sel : s.layers.find((l) => l.datasetId === s.activeDatasetId && l.parentId === null)
  })
  // a workspace always has an active pane
  useEffect(() => setWorkspace(ensureActivePane), [ws.activePane, ws.panes, setWorkspace])
  const pane = ws.panes.find((p) => p.id === ws.activePane) ?? ws.panes[0]
  if (!pane) return <aside className="props panel inspector" />
  const sections = new Set(inspectorSections(pane, facts))
  return (
    <aside className="props panel inspector" key={pane.id}>
      <div className="insp-title">
        <span>{paneTitle(ws, pane)}</span>
        <SideClose side="right" />
      </div>
      <FocusPanel />
      {sections.has('pin') && (
        <div className="insp-pin">
          <span className="insp-label">cells</span>
          <ScopePicker
            value={pane.scope}
            onChange={(s) => s.kind !== 'view' && setWorkspace((w) => setPaneScope(w, pane.id, s))}
            title="Which cells this view shows (genome rows can override it)"
          />
        </div>
      )}
      {sections.has('noCoords') && <p className="muted small">This dataset has no 3-D coordinates — use a Genome, Matrix or Embedding view.</p>}
      {sections.has('layers') && <LayerPanel />}
      {sections.has('subset') && <OperationsPanel />}
      {sections.has('style') &&
        (layer ? (
          <StyleSection layer={layer} hasCells={(facts?.nCells ?? 0) > 1} paneId={pane.id} />
        ) : (
          <>
            <h2>Style</h2>
            <p className="muted">Select a layer.</p>
          </>
        ))}
      {sections.has('chroms') && <ChromLegend />}
      {sections.has('points') && <PointsPanel />}
      {sections.has('genomeRows') && <GenomeInspector pane={pane} />}
      {sections.has('matrix') && (
        <section className="insp-controls">
          <h2>Matrix</h2>
          <MatrixControls pane={pane} />
        </section>
      )}
      {sections.has('embedding') && (
        <section className="insp-controls">
          <h2>Embedding</h2>
          <EmbeddingControls pane={pane} />
        </section>
      )}
      {sections.has('spatial') && (
        <section className="insp-controls">
          <h2>Spatial</h2>
          <SpatialControls pane={pane} />
        </section>
      )}
      {sections.has('stats') && (
        <section className="insp-controls">
          <h2>Chart</h2>
          <StatsControls pane={pane} />
        </section>
      )}
      {sections.has('custom') && (
        <section className="insp-controls">
          <h2>Custom</h2>
          <CustomControls pane={pane} />
        </section>
      )}
    </aside>
  )
}

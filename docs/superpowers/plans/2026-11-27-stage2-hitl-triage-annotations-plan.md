# Stage 2 实施计划：AG-UI 人机中断审批（Visual Triage & QC Gate）与跨视图双向视觉批注

对应规格：`docs/superpowers/specs/2026-11-27-stage2-hitl-triage-annotations-spec.md`

---

## Step 1：规格与计划交叉评审（Gate R1）
- 调用 `gpt 6.2 sol` 只读审查 Stage 2 `spec.md` 与 `plan.md` 与现有 Stage 1 代码的接口契合度、并发/断连竞争条件及安全边界。
- 吸纳有效评审意见更新规格与计划。
- **Verify**：评审所有高/中优先级问题均在方案中闭环。

## Step 2：后端 HITL 中断协议、工具定义与 Python SDK（S2-1 & S2-4）
- 修改 `packages/uchrom-browser/uchrom_browser/control.py`：
  - 新增 `_Interrupt` 数据结构与 `InterruptCancelled` 语义；
  - 在 `ActionBroker` 实现 `create_interrupt`、`get_interrupt`、`list_interrupts`、`resolve_interrupt`、`cancel_interrupt`；
  - 在 `ActionBroker.events(page_id)` 的 `finally` 中自动取消该页未决中断（`reason="page_disconnected"`）；同页新中断自动覆盖旧未决中断（`reason="superseded"`）；
  - 向 `/api/agui/events` 发射标准 `RUN_FINISHED(outcome="interrupt")`、`RUN_STARTED` 及 `CUSTOM` 事件；向 `/api/control/events` 发射 `event: interrupt`；
  - 在 `add_routes` 挂载 `POST/GET /api/agui/interrupts`、`GET/DELETE /api/agui/interrupts/{id}`、`POST /api/agui/interrupts/{id}/resolve`，全部納入 `_guard_hosted()` `403` 守卫（注意保持无 `from __future__ import annotations`）。
- 修改 `packages/uchrom-browser/uchrom_browser/ui_tools.json`：
  - 新增 `add_annotation`、`list_annotations`、`remove_annotation`、`focus_annotation` 四个标准工具定义。
- 修改 `packages/uchrom-browser/uchrom_browser/client.py` 与 `API.md`：
  - 新增 `ws.annotate`、`ws.annotations`、`ws.remove_annotation`、`ws.focus_annotation`、`ws.request_triage`（支持 `pd.DataFrame` 与 `list[dict]`）、`ws.request_qc_gate`、`ws.cancel_interrupt`；
  - 更新 `API.md` 记录 Stage 2 端点与工具契约。
- **Verify**：编写并运行 `packages/uchrom-browser/tests/test_stage2_hitl_annotations.py`（Gate 1 全部协议、双页防伪造 `409`、断连 `<1s` 自愈、Hosted `403` 单测通过）。

## Step 3：前端数据模型、Store 集成与非模态 Triage / QC Dock（S2-2）
- 新建 `packages/uchrom-browser/uchrom_browser/frontend/src/annotations.ts`：
  - 定义 `VisualAnnotation`、类型推断与坐标归一化函数、Matrix 2D 投影框计算、Genome 45° 三角/窗口菱形顶点换算、3D 片段质心定位纯函数。
- 新建 `packages/uchrom-browser/uchrom_browser/frontend/src/triage.ts`：
  - 定义 `ActiveInterrupt`、`TriageItem`、`QcControl`、候选条目自动导航 `locus` 计算（带 25% 边距与双锚点跨度合并）、瞬态预览批注转换、决策汇总与 QC 实时过滤纯函数。
- 修改 `store.ts`、`control.ts`、`actions.ts`：
  - `store.ts` 增加按数据集索引的 `annotations`（增删改清）以及当前页面的 `activeInterrupt` / `triageIndex` / `triageDraft` / `qcDraft`；
  - `control.ts` 导出当前页面 `PAGE_ID` 供 `/api/agui/interrupts/{id}/resolve` 提交校验，并监听 `es.addEventListener('interrupt', ...)` 打开/关闭中断；
  - `actions.ts` 实现 `add_annotation`、`list_annotations`、`remove_annotation`、`focus_annotation`，并在 `getWorkspaceSnapshot()` 输出 `annotations` 与 `active_interrupt`。
- 新建 `components/TriageDock.tsx` 并在 `App.tsx` + `index.css` 挂载：
  - 实现非模态悬浮快审栏（`triage` 快捷键 `y/n/u/[/]`、自动导航、逐条备注、批量接受、提交/取消）与交互式 `qc_gate` 面板（滑块/下拉/开关 + `preview_field` 实时匹配细胞计数与一键视图预览）。
- **Verify**：编写 `src/triage.test.ts` 与 `src/annotations.test.ts`，运行 `npm test` 验证纯函数与状态动作全部通过。

## Step 4：跨视图双向视觉批注渲染、交互打标与侧栏管理（S2-3）
- 新建 `components/AnnotationsPanel.tsx` 并接入 `App.tsx` 的 `LeftSidebar`（新增 `'pins'` 标签页及数量角标）。
- 修改 `components/MatrixView.tsx`：
  - 在 `prepareCanvas` 主画布渲染当前数据集批注与 `triagePreviewAnnotation`（矩形框、对称虚线框、十字线与文字胶囊）；
  - 右上角增加 `📌 Pin` 框选工具按钮（`data-capture="skip"`）与内联标签输入浮层，支持拖拽生成 `matrix_box` 批注。
- 修改 `components/GenomeView.tsx`：
  - 在 `MatrixRow`（`triangle` / `window` / `square`）与 `TrackRow` 绘制基因组批注及 `triagePreviewAnnotation`。
- 修改 `components/EmbeddingView.tsx`（同时覆盖 `SpatialView.tsx`）：
  - 在 `recordable` 主画布绘制 `cell` 双环标签与 `spatial_box` 矩形框；
  - 在 `.emb-tools` 增加 `📌 Pin` 工具按钮（支持点击细胞或拖拽框选区域创建批注）。
- 修改 `components/Viewport.tsx` 与 `components/PickLabel.tsx`：
  - 在 Three.js 场景维护 `annotationsGroup`（3D 锚点球体 `userData.vector = { kind: 'sphere' }` + 双锚点 `THREE.LineSegments` 物理连线），天然兼容 `sceneToSvg` 矢量导出；
  - 在 `PickLabel.tsx` 增加一键 `📌 Pin` 按钮与内联备注框。
- **Verify**：执行 `npm test && npm run build`，确认零编译错误且懒加载分包结构保持不变。

## Step 5：真实 Chromium + WebGL 端到端验收测试（Gate 3 & Gate 4）
- 新建 `packages/uchrom-browser/tests/test_stage2_browser_e2e.py`：
  1. 双标签页并发隔离与断连自愈测试（Tab A 挂起 `triage` + 打批注，Tab B 零影响；关闭 Tab A 后阻塞请求立即解除）；
  2. 非模态 `triage` 快审 + 键盘流 `y/n/u` + 期间 3D 画布交互验证 + `qc_gate` 实时阈值滑块预览闭环；
  3. 3D / Matrix / Spatial 人工打标 → `STATE_DELTA` / `ws.annotations()` 回读 + `ws.annotate` 跨视图投影 + `MatrixView` 与 `3d` 视图 `SVG`/`PDF`/`PNG` 真实矢量导出核验（确认含批注矢量图元且无 `.triage-dock` UI 泄露）；
  4. Gate 4 真实 `kim2020_scihic.chromdata.zarr` 人机共驾闭环（Overlay 得分 → `request_qc_gate` → 差值矩阵 → `request_triage` 核验候选 Loop → 批注落图导出 SVG → 源 `.zarr` 全目录 `mtime_ns` + `SHA256` 100% 零改动）。
- **Verify**：运行 `pytest packages/uchrom-browser/tests/test_stage2_hitl_annotations.py packages/uchrom-browser/tests/test_stage2_browser_e2e.py -v` 100% 通过。

## Step 6：Gate R2 独立交叉评审与全量最终验证
- 调用 `gpt 6.2 sol` 对 Stage 2 全部新增与修改代码、测试做只读交叉评审。
- 核实并修复所有有效问题，重编前端静态包，运行全量前端 + 后端 + Playwright E2E 验证套件。

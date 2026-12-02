# Stage 2 规格说明：AG-UI 人机中断审批（Visual Triage & QC Gate）与跨视图双向视觉批注

日期：2026-11-27
状态：Stage 2 实施规格（人机共驾闭环层）
范围：`packages/uchrom-browser`（Python `control.py` / `agui.py` / `client.py` / `ui_tools.json` / `API.md` + React/Three.js/Canvas 前端 `triage` & `annotations`）

---

## 1. 设计目标与架构不变量

在 Stage 1 已落地的 **内存态 Overlay + 自定义视图 + 视觉定量诊断 + AG-UI SSE 状态总线** 之上，Stage 2 解决空间染色质 / 3D 基因组人机协作的两个核心痛点：
1. **可挂起审批（HITL Interrupts & Visual Triage / QC Gate）**：AI 检出候选染色质环（Loops）、TAD 边界、稀有细胞亚群或建议质控阈值时，可在关键科研判断点挂起等待，科学家在**完全不阻塞画布交互**的原生视图上逐条快审（快捷键 `y/n/u` 自动联动跳转）或拖动阈值滑块实时预览，确认后无损恢复 Python / Agent 分析流程。
2. **可双向指图对话（Bidirectional Cross-Scale Visual Annotations）**：科学家可在 3D 构象、2D 接触/距离矩阵、1D 基因组轨道、空间切片（Spatial）或嵌入图（Embedding）上打钉/框选并附短评，实时通过 AG-UI `STATE_DELTA` 同步给 AI；反之，AI 可通过 `ws.annotate(...)` / `add_annotation` 在多尺度视图上框出显著区域、连线 3D 锚点并一键聚焦（“AI 指着图讲，人指着图问”）。

### 核心不变量
1. **优先复用官方开源标准与成熟库（No Wheel-Reinventing）**：协议层、补丁层与安全层全面采用上游官方开源实现——后端采用官方 `ag-ui-protocol>=1.0.0`（`ag_ui.core` Pydantic 事件模型、`EventEncoder`、`Interrupt`、`RunFinishedInterruptOutcome`、`ResumeEntry`、`AgentCapabilities`）与 RFC 6902 标准库 `jsonpatch`；前端采用官方 `@ag-ui/core`、`@ag-ui/client`、`fast-json-patch` 与 `DOMPurify`；科学渲染层继续复用 `Three.js + Vega-Lite + recordable Canvas 2D`。
2. **数据源只读不变量（Read-Only Store Invariant）**：所有视觉批注（Annotations）与审批会话（Interrupts）仅驻留于浏览器与服务端受限内存，**绝不写入或修改磁盘 `.chromdata.zarr` / `.cdz` / `.cool` / `.scool` 文件**。
3. **公网 Hosted 零常驻守卫**：当 `hosted=True` 时，所有新增 `/api/agui/interrupts*` 路由与原有 `/api/control/*`、`/api/agui/*` 一致统一返回 HTTP `403`。
4. **双标签页（`page_id`）严格隔离与断连自愈**：
   - 每个挂起审批（Interrupt）与视觉批注（Annotation）严格归属于目标 `page_id`，严禁跨标签页显示或跨页伪造提交（`page` 不匹配返回 `409`）。
   - 当目标浏览器标签页关闭或 SSE 断开时，该页面挂起的 Interrupt 立即以 `status="cancelled", reason="page_disconnected"` 唤醒解除阻塞，绝不死等超时。
5. **全格式矢量与位图导出保真**：2D 矩阵/基因组/空间/嵌入视图上的视觉批注通过 `recordable` Canvas 绘制，3D 视图上的批注球体与锚点连线挂载 `userData.vector` / `THREE.LineSegments`，保证 `capture_view(format="png" | "svg" | "pdf")` 自动包含真实可编辑矢量批注，同时所有交互按钮/浮层标注 `data-capture="skip"` 零 UI 噪音泄露。

---

## 2. 模块 S2-1：AG-UI 人机中断与恢复协议（HITL Interrupt Broker）

### 2.1 服务端状态机（`uchrom_browser/control.py` & `agui.py`）
- **Hosted 前置守卫**：当 `hosted=True` 时，通过 HTTP 中间件在请求体解析之前对所有 `/api/control/*` 与 `/api/agui/*` 路径直接返回 `403`，确保畸形请求体同样返回统一 `403`。
- **配额与边界限制（超限返回 `422`）**：
  - `MAX_TRIAGE_ITEMS = 200`、`MAX_QC_CONTROLS = 32`、`MAX_INTERRUPT_BYTES = 262144`（256 KiB）、`MAX_ANNOTATIONS_PER_DATASET = 200`、`MAX_LABEL_LEN = 160`、`MAX_NOTE_LEN = 1000`；仅淘汰已完成历史中断（上限 64 条），绝不淘汰 `pending` 中断。
- `ActionBroker` 新增内存表 `_interrupts: Dict[str, _Interrupt]`：
  - 字段：`id: str`（`int_<hex>`）、`page_id: str`、`dataset_id: Optional[str]`（创建时绑定目标数据集，防止切换数据集串境）、`kind: "triage" | "qc_gate"`、`title: str`、`prompt: Optional[str]`、`items: List[Dict]`、`controls: List[Dict]`、`auto_navigate: bool`、`status: "pending" | "resolved" | "cancelled"`、`reason: Optional[str]`、`result: Optional[Dict]`、`created_at: float`、`resolved_at: Optional[float]`、`future: asyncio.Future`。
- **单次原子终态结算（`_settle_interrupt`）**：
  - 所有终态流转（`resolve`、`cancel`、`timeout`、`superseded`、`page_disconnected`）统一经由同步原子方法 `_settle_interrupt` 执行一次 `pending -> resolved|cancelled` 转换；等待侧使用 `asyncio.wait_for(asyncio.shield(intr.future), timeout)`，超时进入同一结算路径（`reason="timeout"`），杜绝并发二次发射事件或 `CancelledError` 竞态。
- **SSE 重连幂等回放与断连归属校验**：
  - `_Page` 携带唯一连接对象标识：仅当 `self._pages.get(page_id) is page`（未被同 `page_id` 新连接接管）断开时，才将该页 `pending` 中断结算为 `reason="page_disconnected"`；`events(page_id)` 发送 `hello` 后若该 `page_id` 存在 `pending` 中断，立即幂等回放 `event: interrupt`（`action: "open"`）。
- **AG-UI v1.0 官方标准事件发射（`/api/agui/capabilities` & `/api/agui/events`）**：
  - `GET /api/agui/capabilities` 返回经 `ag_ui.core.AgentCapabilities` 校验的能力声明（启用 `state`、`tools` 与 `humanInTheLoop`）。
  - 所有中断生命周期事件均通过 `ag_ui.core` 官方模型构造并由 `ag_ui.encoder.EventEncoder` 编码，携带 `metadata={page, dataset_id}` 与稳定 `runId=f"run_{intr.id}"`。
  - 挂起创建时发射 `RunFinishedEvent(outcome=RunFinishedInterruptOutcome(type="interrupt", interrupts=[Interrupt(...)]))` + `CustomEvent(name="uchrom.interrupt.opened")`；结算恢复时接收标准 `ResumeEntry` 并发射 `RunStartedEvent(input=RunAgentInput(..., resume=[ResumeEntry(...)]))` + `CustomEvent(name="uchrom.interrupt.resolved")`。

### 2.2 HTTP 接口契约
- `POST /api/agui/interrupts`
  - 请求体：`{"kind": "triage" | "qc_gate", "title": str, "prompt"?: str, "items"?: [...], "controls"?: [...], "auto_navigate": bool = True, "wait": bool = True, "timeout": float = 300.0, "page"?: str}`。
  - 校验：`kind == "triage"` 要求非空 `items`（每项含非空 `id`, `label`）；`kind == "qc_gate"` 要求非空 `controls`（每项含非空 `key`, `label`, `kind` $\in$ `{"slider", "number", "select", "boolean"}`）；非法输入返回 `422`，无连接页面返回 `409`。
  - 行为：`wait=False` 立即返回描述符 `{"id", "page", "kind", "status": "pending", ...}`；`wait=True` 异步等待人工提交，超时将中断标为 `cancelled`（`reason="timeout"`）并返回 HTTP `504`（同步通知前端收起浮层）。
- `GET /api/agui/interrupts?page=<id>`
  - 返回该页面的当前 `pending` 中断及最近历史列表（用于状态核验与断线重连同步）。
- `GET /api/agui/interrupts/{interrupt_id}?wait=false&timeout=300`
  - 查询单条中断状态；`wait=true` 时长轮询等待直至结算。
- `POST /api/agui/interrupts/{interrupt_id}/resolve`
  - 请求体：`{"page": str, "status": "resolved" | "cancelled", "decisions"?: [...], "values"?: {...}, "note"?: str}`。
  - 校验：未知 `id` → `404`；`req.page != intr.page_id` → `409`（防跨标签页串扰）；已完成幂等返回现有结果。
  - 对 `triage` 自动汇总 `accepted_ids`, `rejected_ids`, `unsure_ids`；对 `qc_gate` 校验并规范化 `values`。
- `DELETE /api/agui/interrupts/{interrupt_id}`
  - 主动取消挂起中断（`status="cancelled", reason="cancelled_by_caller"`）并通知页面关闭浮层。

---

## 3. 模块 S2-2：非模态候选结构快审（Visual Triage）与交互质控门控（QC Gate）

### 3.1 前端状态与控制接入（`triage.ts`, `TriageDock.tsx`, `control.ts`, `store.ts`）
- `store.ts` 维护当前页面的 `activeInterrupt: ActiveInterrupt | null`、`triageIndex: number`、`triageDraft: Record<string, { decision: TriageDecision; note: string }>`、`qcDraft: Record<string, number | string | boolean>`。
- `getWorkspaceSnapshot()` 导出 `active_interrupt: { id, kind, title, status, cursor } | null`，纳入 `describe_workspace()` 与 `STATE_DELTA`。
- **非模态悬浮坞（`TriageDock.tsx`）**：
  - 挂载于 `App.tsx`，带 `data-capture="skip"`，悬浮于工作区底部中央，仅自身卡片响应指针事件，**绝不遮挡或拦截周围 3D 旋转、矩阵拖拽平移、Lasso 圈选或色标调整**，且支持一键最小化折叠/展开。

### 3.2 模式 A：`kind === "triage"`（候选 Loop / TAD / 差异位点 / 细胞亚群快审）
- **自动跨视图导航与高亮预览**：
  - 当前选中候选条目切换时（初始化、点击条目、上/下一条、快捷键流转）：
    - 若含基因组坐标 `(chrom, start, end[, chrom2, start2, end2])` 且 `auto_navigate !== false`：自动计算带上下文边距（跨度 25% padding）的窗口更新 `locus`（同染色体双锚点自动覆盖 `[min(start, start2) - pad, max(end, end2) + pad]`）；
    - 若含 `cell_id`：调用 `focusCell(cell_id)`；若含 `cells: string[]`：调用 `select_cells` 高亮细胞群；
    - 生成瞬态高亮预览 `triagePreviewAnnotation`，在 3D、Matrix、Genome、Spatial/Embedding 视图以醒目脉冲虚线框/锚点连线标出当前待审目标。
- **零摩擦键盘流**：
  - 当焦点不在 `<input>` / `<textarea>` / `<select>` 且无修饰键时：
    - `y` / `1` → `accept` 并自动跳至下一未决项；
    - `n` / `2` → `reject` 并自动跳至下一未决项；
    - `u` / `3` → `unsure` 并自动跳至下一未决项；
    - `[` / `ArrowLeft` 与 `]` / `ArrowRight` → 上一项 / 下一项。
- 支持逐项备注输入、`Accept remaining` 批量填充、`Submit Review`（回传 `/api/agui/interrupts/{id}/resolve`）与 `Cancel`。

### 3.3 模式 B：`kind === "qc_gate"`（交互式质控阈值与参数门控）
- 支持控件类型：`slider`（滑块 + 数值回显）、`number`、`select`、`boolean`。
- **实时细胞过滤预览**：控件可声明可选绑定 `preview_field?: string` 与 `preview_op?: ">=" | "<=" | "=="`（支持数据集原生 `cell_fields` 与 Stage 1 注入的临时 `cell_field` Overlay）：
  - 拖动滑块时实时统计并在面板显示 `Live preview: K / N cells match`，支持一键 `Preview in views` 将匹配细胞同步至全局 `selection` 在 3D / Spatial / Embedding 中实时高亮验真；
  - 点击 `Approve & Continue` 将最终确认的参数字典 `values`（及匹配细胞统计 `matched_n_cells`）提交至 `/api/agui/interrupts/{id}/resolve`。

---

## 4. 模块 S2-3：跨尺度双向视觉批注（Bidirectional Visual Annotations）

### 4.1 统一批注数据模型（`annotations.ts`）
```ts
export type AnnotationKind = 'locus' | 'matrix_box' | 'cell' | 'spatial_box' | 'point_3d'
export type AnnotationAuthor = 'user' | 'agent'

export interface VisualAnnotation {
  id: string
  dataset_id: string
  author: AnnotationAuthor
  kind: AnnotationKind
  label: string
  note?: string | null
  color: string
  created_at: number
  // 基因组 1D / 2D 锚点
  chrom?: string | null
  start?: number | null
  end?: number | null
  chrom2?: string | null
  start2?: number | null
  end2?: number | null
  // 细胞 / 细胞群锚点
  cell_id?: string | null
  cells?: string[] | null
  // 2D 嵌入 / 空间切片框选锚点 ('spatial:<key>:<region>' | 'embedding:<key>')
  space?: string | null
  x?: number | null
  y?: number | null
  x2?: number | null
  y2?: number | null
  // 3D 世界坐标锚点
  position?: [number, number, number] | null
}
```

### 4.2 跨视图精确投影契约与原生矢量导出
1. **`MatrixView.tsx`（含 `yOff` 双轴视口与 `chrom="*"` 全基因组布局）**：
   - 严格通过 `matrixViewport(locus, W, H, yOff)` 双向推导 X/Y 屏幕与基因组坐标（而非假设 Y 轴等于 `locus`）；当 `locus.chrom === "*"` 时，使用数据集 `layout` 染色体偏移量完成染色体局部坐标 ↔ 全基因组拼接坐标换算。
   - 在 `prepareCanvas`（`recordable` 2D 上下文）绘制 `matrix_box` / `locus` 批注框与纯文本标签（不经 `innerHTML`）。右上角提供 `📌 Pin` 框选工具（`data-capture="skip"`）。
2. **`GenomeView.tsx`（分形状 `triangle` / `window` / `square` 与 `flip` 几何投影）**：
   - 对 `triangle` 与 `window` 形状按 `TriangleGeom`（中点映射 X、间距映射深度 `t`、支持 `flip` 与 `maxDist` 裁剪）将二维区间对映射为精确四顶点多边形；对 `square` 形状独立映射双轴；支持 `chrom === "*"` 偏移换算；在 `TrackRow` 绘制纵向区间带。
3. **`EmbeddingView.tsx` & `SpatialView.tsx`（显式 `yDown` 与 `plot + zoom` 双向换算）**：
   - 矩形框四角与指针拾取统一通过当前生效的 `Plot`（自动区分 `SpatialView` `yDown=true` 图像坐标系与 `EmbeddingView` `yDown=false` 常规坐标系，兼容 `image.extent`）叠加 `View2D` 缩放平移变换计算。
4. **`Viewport.tsx` & `PickLabel.tsx`（对齐 `entry.placed` 渲染态三维几何）**：
   - 基因组/细胞锚点统一在目标图层的渲染态 `entry.placed` 几何体（已完成长键切割、染色体 `explode` 分离及多细胞 `tile` 平铺）上解析质心；纯 `point_3d` 若绑定 `cell_id` 同样跟随渲染态坐标或 `t.points` 定位；当目标细胞/染色体在当前视图隐藏时自动隐藏对应三维标记。球体设置 `userData.vector = { kind: 'sphere' }`，双锚点连线使用 `THREE.LineSegments`，保证屏幕渲染与 `sceneToSvg` 矢量导出完全一致。
5. **`LeftSidebar` 批注管理面板（`AnnotationsPanel.tsx`）**：
   - 在左侧栏顶部 Tab 新增第 3 项 `'pins'`（显示当前批注数量角标），列出全部 `user` / `agent` 批注，支持一键聚焦跳转（`focus_annotation`）、编辑备注、单条删除与清空。

---

## 5. 模块 S2-4：统一工具契约（`ui_tools.json`）与 Python SDK（`client.py`）

### 5.1 新增前端 Actions（`ui_tools.json` & `actions.ts`，自动同步至 WebMCP 与 Python）
1. `add_annotation`：创建视觉批注（默认 `author="agent"`，支持 `focus=true` 创建后立即跳转聚焦），返回规范化 `VisualAnnotation`。
2. `list_annotations`：按可选 `author` / `kind` 过滤返回当前数据集全部视觉批注。
3. `remove_annotation`：按 `id` 删除单条或 `clear_all=true` 清空当前数据集批注。
4. `focus_annotation`：按 `id` 自动联动跳转 `locus`、`focusCell` / `selection` 及空间分区 `region`。

### 5.2 Python SDK 扩展（`uchrom_browser/client.py`）
- `ws.annotate(label, *, kind=None, note=None, color=None, chrom=None, start=None, end=None, chrom2=None, start2=None, end2=None, cell_id=None, cells=None, space=None, x=None, y=None, x2=None, y2=None, position=None, focus=False, page=None) -> dict`（自动根据传入锚点推断默认 `kind`！）
- `ws.annotations(*, author=None, kind=None, page=None) -> list[dict]`
- `ws.remove_annotation(annotation_id=None, *, clear_all=False, page=None) -> dict`
- `ws.focus_annotation(annotation_id, *, page=None) -> dict`
- `ws.request_triage(items, *, title="Review candidates", prompt=None, auto_navigate=True, wait=True, timeout=300.0, page=None) -> dict`（`items` 支持传入 `list[dict]` 或 `pandas.DataFrame`！）
- `ws.request_qc_gate(controls, *, title="Confirm QC parameters", prompt=None, wait=True, timeout=300.0, page=None) -> dict`
- `ws.cancel_interrupt(interrupt_id) -> dict`

---

## 6. 一次性验收标准（4 级硬核门禁 + 双轮交叉评审）

- **Gate 1（Backend HITL Protocol & Multi-Tab Safety `pytest`）**：
  - `triage` 与 `qc_gate` 完整挂起 → 查询 → 提交闭环；AG-UI `/api/agui/events` 精确收到 `RUN_FINISHED(outcome="interrupt")` 与恢复后的 `RUN_STARTED`；
  - 双标签页隔离：Tab A 挂起中断时 Tab B 无中断，且用 Tab B 的 `page_id` 尝试 `resolve` Tab A 的中断被 `409` 拒绝；
  - 断连自愈与取消：模拟目标浏览器页面 SSE 断开时，阻塞中的 `request_triage` 在 `< 1s` 内立即返回 `status="cancelled", reason="page_disconnected"`；`cancel_interrupt` 与同页新中断覆盖 `superseded` 均正常结算；
  - Hosted 安全守卫：`hosted=True` 下所有 `/api/agui/interrupts*` 路由统一返回 `403`。
- **Gate 2（Frontend Unit Tests `vitest` & Bundle Build）**：
  - `triage.test.ts`：候选条目窗口计算（单区间与同染色体跨距 Loop 自动带 padding 窗口）、键盘决策状态流转与汇总计算、QC 控件默认值/边界夹紧与实时字段过滤计数；
  - `annotations.test.ts`：批注类型自动推断、坐标校验、跨视图投影几何换算（Matrix 2D 框、Genome 45° 三角/窗口菱形顶点、3D 染色质片段质心定位）；
  - `npm test` 100% 通过，`npm run build` 零报错且 `vegaRuntime` 保持独立懒加载分包。
- **Gate 3（Real Headless Chromium + WebGL Playwright E2E）**：
  - **双标签页防串扰实测**：同时打开 Tab A 与 Tab B，向 Tab A 发起 `ws.request_triage` 与 `ws.annotate` → 验证仅 Tab A 出现 `.triage-dock` 与批注，Tab B DOM 与 `ws.describe(page=tab_b)` 零变化；关闭 Tab A 验证挂起请求立即自愈退出；
  - **非模态快审与键盘流实测**：Python 后台线程发起 3 条候选 Loop 的 `ws.request_triage` → 浏览器自动跳转第 1 条 `locus` → 验证快审期间 3D 画布仍可正常交互 → 在真实页面按快捷键 `y`、`n`、`u` 并点击提交 → Python 线程精确拿到 `accepted_ids` / `rejected_ids` / `unsure_ids`；
  - **交互式 QC Gate 实时预览实测**：发起绑定 `qc_score` 字段的 `ws.request_qc_gate` → 在浏览器拖动滑块改变阈值并点击预览 → 验证匹配细胞数实时更新且 `Approve` 后 Python 精确收到新阈值；
  - **双向指图与多格式矢量导出实测**：
    - 人 → AI：在 3D 视图点击位点打 `📌 Pin`，在 `MatrixView` 拖拽框选创建 `matrix_box` 批注 → 验证 AG-UI `STATE_DELTA` 与 `ws.annotations()` 实时回读到两条 `user` 批注及精确坐标；
    - AI → 人：Python 调用 `ws.annotate(..., chrom="chr1", start=..., end=..., chrom2="chr1", start2=..., end2=..., focus=True)` → 验证 `MatrixView`、`GenomeView`、`3d` 视图同步渲染批注，且对 `MatrixView` 与 `3d` 视图执行 `ws.capture(format="svg")` / `pdf` / `png` 解析确认包含真实矢量几何节点且不含 `.triage-dock` 等交互按钮噪音。
- **Gate 4（Real Chromatin Dataset End-to-End Human-AI Co-Driving Workflow）**：
  - 在真实染色质数据集（`kim2020_scihic.chromdata.zarr` 及 3D 多模态追踪数据集）上完整跑通：“AI 注入单细胞得分 Overlay → 发起 `request_qc_gate` 由人工确认亚群筛选阈值 → AI 计算候选差异互作环并注入差值矩阵 Overlay → 发起 `request_triage` 由人工快捷键逐条核验真阳性 Loop → AI 将通过审核的 Loop 写入跨视图视觉批注并导出可编辑矢量 SVG → 校验源 `.chromdata.zarr` 全目录 `mtime_ns` 与 `SHA256` 100% 零改动”。
- **Gate R1 & R2**：通过 `gpt 6.2 sol` 完成方案评审（Gate R1）与代码/E2E 终审（Gate R2），修复全部有效问题后执行最终全量回归验证。

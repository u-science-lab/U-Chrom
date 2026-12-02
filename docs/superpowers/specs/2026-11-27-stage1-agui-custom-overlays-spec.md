# Stage 1 规格说明：Ephemeral Overlays、Custom Vega-Lite/对比视图、视觉诊断与 AG-UI 双向总线

日期：2026-11-27
状态：Stage 1 实施规格（待 Gate R1 交叉评审）
范围：`packages/uchrom-browser`（Python server/data/control/agui/client + React/Three.js/Vega-Lite frontend + `API.md` + `ui_tools.json`）

---

## 1. 架构原则与不变量

1. **保持主 UI 架构极简不变**：不将现有的 `Zustand + Three.js + Canvas 2D + ui_tools.json` 迁移至重型 Agent 框架。AG-UI 协议作为**控制与状态同步平面（Control Plane）**，与现有的 `control.py` / `webmcp.ts` / `ub.connect()` 平级并存、100% 向下兼容。
2. **数据源只读不变量（Read-Only Store Invariant）**：任何临时衍生数据（Overlay）、自定义图表/图片（Artifact）只存在于服务端与浏览器的受限内存中，**绝不写入或修改磁盘上的 `.chromdata.zarr` / `.cdz` / `.cool` / `.scool` 文件**。
3. **公网 Hosted 零常驻守卫**：当 `server.py` 以 `hosted != None` 启动时，所有 `/api/control/*` 与 `/api/agui/*` 端点统一返回 HTTP `403`；所有 Overlay 与 Artifact 严格隔离在 `SessionStores` 的访客会话内并受内存上限约束。
4. **双标签页精确路由与单调版本号**：浏览器页面以 `page_id` 唯一标识，所有状态快照维护单调递增 `revision`，支持显式 `page` 参数定位与默认最近聚焦页切换，严禁跨标签页串扰。

---

## 2. 模块 F1：内存态临时数据叠加层（Ephemeral Overlays）与跨行同尺锁定

### 2.1 后端内存注册表（`uchrom_browser/data.py` & `hosted.py`）
- `Dataset` 新增线程安全内存容器：
  - `_overlays: OrderedDict[Tuple[str, str], Dict[str, Any]]`（按 `(kind, key)` 索引，保留 LRU 访问/插入顺序）
  - `_overlay_bytes: int`、`_overlay_rev: int`、`max_overlay_bytes: int`（本地默认 `128 MiB`；`HostedConfig.max_overlay_bytes` 默认 `16 MiB`）
- **冲突守卫**：不允许用 Overlay `key` 覆盖数据集原生字段/track/interval/contact_map（抛出 `ValueError` → HTTP `422`）；允许对同一 `(kind, key)` 做幂等覆盖更新（upsert）。
- **内存配额与淘汰**：
  - 单条 Overlay 超过 `max_overlay_bytes` 时抛出 `MemoryError` → HTTP `413`。
  - 总占用超限时按 LRU 顺序淘汰最旧条目，在响应中返回 `evicted: [{"kind", "key"}]` 并立即清理相关服务端缓存。
- **支持的 4 类 Overlay 载荷与接入点**：
  1. `cell_field`：
     - 输入：`{kind: "cell_field", key, label?, field_kind?: "numeric"|"category", cell_ids: str[], values: (float|str|None)[]}`
     - 校验：`len(cell_ids) == len(values)`，至少 1 个已知细胞命中 `known_cells()`（否则 `LookupError` → `422`），数值型至少 1 个有限值，分类型基数 `1..200`。
     - 接入：`Dataset.cell_fields()`（标记 `"overlay": True`）、`Dataset.cell_values(field)`、`Dataset.cell_info(cell_id)` 以及 `Dataset.group_cells("field:<key>=<val>")` / `group_info(...)`。
  2. `track`：
     - 输入：`{kind: "track", key, label?, chrom?, chroms?, starts: int[], ends: int[], values: (float|None)[]}`
     - 校验：`chrom` 存在于 `genome_layout()`，`ends > starts >= 0`，按染色体有序切分存储。
     - 接入：`Dataset.track_names()`（`level="overlay"`, `grid=f"overlay:{key}"`, `overlay=True`）、`Dataset.tracks(...)`（在 `_index_segments()` 采样分流之前优先处理 `level == "overlay"`，支持单染色体切片及 `chrom="*"` 全基因组自动拼接）。
  3. `intervals`：
     - 输入：`{kind: "intervals", key, interval_kind?: "domain"|"segment"|"peak"|"pair"|null, columns: str[], rows: any[][]}`
     - 校验：`{"chrom", "start", "end"} <= set(columns)`，已知染色体且 `end > start >= 0`。
     - 接入：`Dataset._interval_table(key)` 与 `Dataset.interval_tables()`（`overlay=True`）。
  4. `matrix`：
     - 输入：`{kind: "matrix", key, label?, value_kind: "distance"|"count"|"balanced"|"contact_frequency"|"log2_ratio"|"diff", unit?, chrom?, starts?, ends?, matrix?, matrix_b64?, by_chrom?}`
     - 编码：`matrix_b64` 为小端 `<f4` 二维方阵字节流（`N×N`），非有限值自动转为 `NaN`；支持单染色体和按染色体字典 `by_chrom`（用于全基因组 `chrom="*"`）。
     - 接入：`Dataset.contact_maps()`（`kind="overlay"`, `per_cell=False`, `overlay=True`, `revision`）与 `Dataset.contacts(key, chrom, start, end, ...)`（切片并复用 `_pool_square` 降采样，编码返回标准二进制矩阵流，header `"value"` 保留 `value_kind`）。

### 2.2 HTTP API 与 Python Client（`server.py` & `client.py`）
- `GET /api/datasets/{id}/overlays`
- `POST /api/datasets/{id}/overlays` → 返回 `{"overlay": ..., "evicted": [...], "summary": ds.summary()}`
- `DELETE /api/datasets/{id}/overlays/{key}?kind=...` → 返回 `{"removed": True, "summary": ds.summary()}`
- Python `ws.push_overlay(kind, key, data=None, *, dataset_id=None, page=None, **kwargs)`：
  - 直接接收 `pandas.Series` / `pandas.DataFrame` / `numpy.ndarray` / `dict` / `(cell_ids, values)`，自动序列化为紧凑 `matrix_b64` 或 JSON；
  - 写入后若存在活跃浏览器连接，自动触发目标页面 `refresh_dataset` 刷新内存 `datasets` 摘要与相关缓存（清理旧 `cellValues`；在 `GenomeView` 的 `tracks`/`intervals`/`matrix` 请求及 `MatrixView` 请求的缓存键、依赖项和 HTTP 查询参数 `rev` 中统一纳入 `overlay_revision`，保证同键覆盖更新后已打开视图立即重取最新数据）。
- Python `ws.list_overlays(...)` / `ws.remove_overlay(...)`。

### 2.3 自适应色标与跨行同尺锁定（`colormaps.ts`, `matrix.ts`, `genomeRows.ts`, `store.ts`, `GenomeView.tsx`, `MatrixView.tsx`）
- `matrix.ts:scaleFor` 将 `'log2_ratio' | 'diff' | 'zscore'` 统一映射为 `'ratio'`（默认采用对称发散色标 `rdbu_r`）。
- `colormaps.ts:autoRange` 对 `kind === 'ratio'` 且 `diverging === true` 时，只要存在有限非零值，即使当前视窗内全部同号，也返回 `[-m, m]`（`m = max(|lo|, |hi|)`），保证正负语义恒定。
- **跨行/跨面板同尺锁定（`scaleGroup`）**：
  - `GenomeRow` 与 `PaneOptions` 新增 `scaleGroup?: string | null`（`open_view` / `update_view` 接口对应参数 `scale_group`）。
  - `store.ts` 维护当前已挂载行/面板的 `autoRanges`（卸载时注销）。同一 `(datasetId, kindFamily, scaleGroup)` 内所有已挂载视图共享联合极值 `[min_i(lo_i), max_i(hi_i)]`（含任一发散成员时取 `[-M, M]`），并在 `GenomeView` TrackRow 与 MatrixRow / `MatrixView` 同步生效。

---

## 3. 模块 F2：非内置自定义视图（`PaneType = 'custom'`）

### 3.1 工作区与 Artifact 存储分离
- `workspace.ts` 新增 `PaneType = 'custom'`。
- 为防止大数据规格撑爆浏览器 5 MB `localStorage`：
  - 服务端新增 `POST / GET / DELETE /api/datasets/{id}/artifacts`（受同一数据集内存配额管控）。
  - `Pane` 仅持久化轻量字段（`artifactId`, `customTitle`, `compareMode`, `swipe`, `blendOpacity`, `syncLocus`, `syncSelection`）；完整 `CustomViewSpec` 存储在 `useStore.customSpecs` 及服务端 `/artifacts/{artifactId}`。

### 3.2 三种渲染形态（`customSpec.ts` + `vegaRuntime.ts` + `CustomView.tsx`）
1. **`kind: "vega-lite"`（懒加载通用声明式图表）**：
   - `vega` 与 `vega-lite` 仅在 `vegaRuntime.ts` 中引用，通过 `import('../vegaRuntime')` 懒加载，打入独立 chunk，不增大首屏包体。
   - **安全与鲁棒性**：禁止 `spec.data.url` 加载任意外部 `http(s)://` 地址；数据中的 `NaN`/`Infinity` 自动转为 `null`；容器宽高（`useSize`）与亮/暗主题（`useTheme`）自动注入 `config`。
   - **双向主键联动**：
     - `bindings?: { cellField?: string; groupField?: string; chromField?: string; startField?: string; endField?: string; locusAxis?: 'x' | 'y' }`（默认自动嗅探 `cell_id`, `chrom`, `start`, `end`）。
     - **图 → 全局**：点击数据点命中 `cell_id` 调用 `focusCell`；框选/多选命中多个 `cell_id` 调用 `select_cells`；点击/选区含 `chrom + start` 调用 `set_locus`。
     - **全局 → 图**：监听全局 `selection` / `focusCell` / `locus`，通过 Vega signal/opacity 表达式在 1 帧内同步高亮选中细胞/区间；当 `locusAxis` 与当前 `locus.chrom` 匹配且 `syncLocus !== false` 时同步视窗域。
   - **矢量导出保障**：`<= 5000` 点使用 Vega SVG 渲染器直接内联导出；`> 5000` 点使用 Canvas 渲染并注册 `vectorHooks` 调用 `view.toSVG()`，保证 `capture_view(format="svg"|"pdf")` 始终输出真实可编辑矢量图。同时修复 `capture.ts:inlineSvg` 对 `display:none`/`opacity:0` 隐藏辅助节点及 `<g opacity>` 的处理。
2. **`kind: "image_compare"`（任意图像/SVG 自适应对齐对比）**：
   - 接收 `primary`（必填）与 `secondary`（可选）图像（PNG/WebP data URI 或路径）或内联 SVG（经 `DOMParser` 白名单净化，剥离 `<script>`, `<foreignObject>`, `on*`, `javascript:`）。
   - 支持 `single | split | swipe | blend` 四种对比模式；绑定 `locusBounds` 且匹配当前 `locus.chrom` 时随轴自适应裁剪对齐。
3. **`kind: "sandbox_html"`（强隔离 HTML 微应用）**：
   - 使用 `<iframe sandbox="allow-scripts" referrerPolicy="no-referrer" srcDoc={...}>`（**严禁** `allow-same-origin`）。
   - 注入受控 `window.uchrom` `postMessage` 桥：父页面严格校验 `event.source === iframe.contentWindow` 与参数 schema 后执行 `select_cells` / `focus` / `set_locus`，并向子页面推送 `{source: 'uchrom-host', type: 'state', payload}`。

---

## 4. 模块 F3：AI 视觉诊断与多视角 3D 快照（Diagnostic `capture_view`）

- 扩展 `capture_view`（新增可选参数 `include_diagnostics?: boolean`、`camera_presets?: ("current"|"xy"|"xz"|"yz")[]`；未传时保持原有返回格式 100% 不变）：
  - `diagnostics` 包含：`pane`, `type`, `locus`, `effective_ranges`（`id`, `kind`, `min`, `max`, `cmap`, `log`, `scale_group`, `nan_fraction`, `clipped_low_fraction`, `clipped_high_fraction`）, `visible_n_cells`, `selected_n_cells`, `canvas_non_bg_fraction`, `warnings`（如 `all_nan`, `high_nan_fraction`, `scale_saturated_high`, `scale_saturated_low`, `blank_render`）, 以及 3D 视角的 `camera: { position, quaternion, target }`。
  - 3D `camera_presets`：通过 `Viewport.tsx` 注册的 `CameraHook` 强制关闭动态降采样（`setMoving(false)`），依次拍摄所选视角存入 `views[preset]`，并在 `finally` 中**直接恢复原始 `position`, `up`, `quaternion`, `controls.target` 并重绘（不调用 `controls.update()` 以免 TrackballControls 引入四元数漂移）**，保证恢复误差 `< 1e-6`。

---

## 5. 模块 F4：AG-UI 兼容双向事件与控制总线

- 新增 `uchrom_browser/agui.py`：实现 RFC 6901 pointer 转义、RFC 6902 `json_patch_diff` / `apply_json_patch`，以及标准 AG-UI 事件封装（`RUN_STARTED`, `RUN_FINISHED`, `RUN_ERROR`, `STATE_SNAPSHOT`, `STATE_DELTA`, `TOOL_CALL_START/ARGS/END/RESULT`, `ACTIVITY_SNAPSHOT/DELTA`, `CUSTOM`）。
- 扩展 `control.py` & `server.py`：
  - `POST /api/control/state` / `GET /api/control/state?page=`：页面将防抖（~40ms）的 `getWorkspaceSnapshot()` 附带 `page` 与单调递增 `revision` 同步至服务端；`runAction` 结束后立即强制刷新状态再返回结果。
  - `GET /api/agui/events?page=&thread_id=`：标准 AG-UI SSE 流（`RUN_STARTED` → `STATE_SNAPSHOT` → 实时 `STATE_DELTA` / `TOOL_CALL_*` / `ACTIVITY_*`）。
  - `POST /api/agui/activity`：允许 Python `with ws.activity(text, hint=...):` 或外部 Agent 向指定页面推送实时进度，驱动前端现有 `useActivity` / `ActivityCard.tsx` 展示。
- 扩展 `client.py`：`Workspace(url, timeout=30.0, page=None)` 支持 `ws.bind_page(page_id)`、`ws.state(page=None)`、`ws.subscribe(page=None)`、`ws.activity(...)`、`ws.push_overlay(...)`、`ws.open_custom_view(...)`。

---

## 6. 一次性验收标准（4 级门禁）

- **Gate 1（Backend & Protocol pytest）**：四类 Overlay CRUD + `.chromdata.zarr` 文件列表/mtime/SHA256 零变化 + `field:<overlay>=<val>` 分组查询 + 冲突 `422`/超限 `413`/LRU 淘汰 + Hosted 会话隔离与 `/api/agui/*` `403` + RFC 6902 diff/patch 10 步一致性。
- **Gate 2（Frontend Vitest）**：`NaN`/`Inf`/常值/全负 signed `ratio` 自适应、`scaleGroup` 联合极值与卸载清理、Vega-Lite 懒加载编译与主题/主键绑定、SVG 净化、Action 状态一致。
- **Gate 3（Real Chromium Playwright E2E + Two-Tab Isolation）**：
  - 双标签页并发连接与焦点切换，指定 `page` 与默认聚焦页操作零串扰，各自 `revision` 单调；
  - `vega-lite` 点击/框选与 `selection`/`locus` 双向联动；`image_compare` `swipe`/`blend`；`sandbox_html` 无 `allow-same-origin` 且 `window.parent.document`/`localStorage` 抛 `SecurityError`，`postMessage` 桥正常；
  - `PNG`/`SVG`/`PDF` 导出均合法且 SVG 含真实矢量节点（无隐藏节点泄露）；
  - `include_diagnostics=true` 精确检出过曝 (`clipped_high_fraction > 0.5`) 与全空 (`nan_fraction == 1.0`)；3D 多视角快照后相机恢复误差 `< 1e-6`；
  - 生产构建 `npm run build` 产出的 `static/` 无 `STALE_SERVER_MESSAGE` 且 `vegaRuntime` 为独立懒加载 chunk。
- **Gate 4（Real Chromatin Workflow E2E）**：在真实染色质数据集（含 `/Users/bakezq/.cache/uchrom/kim2020_scihic/kim2020_scihic.chromdata.zarr` 及多模态 3D 追踪 store）上完整执行“页面选区 → `with ws.activity` 计算差值矩阵与火山图 → `ws.push_overlay` → `scaleGroup` 同尺 `GenomeView` + 联动 `CustomView` → 点击火山图跳转 `locus` → 诊断型 SVG 导出 → 源 `.zarr` 零修改”闭环，且老测试集 100% 通过。

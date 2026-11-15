# 05 · GIS 与地图

## 1. 概念对照：ArcObjects → 新栈

| 旧（ArcGIS Engine） | 新 |
|---|---|
| `AxMapControl`（117 个文件涉及） | OpenLayers `Map`（封装为 `MapView` 组件） |
| `AxTOCControl` + 图层右键菜单 | 图层树（Vue 组件）+ 命令系统右键菜单 |
| `AxPageLayoutControl`、`.mxd` 模板 | v1：画布合成导出；后续：JSON 版面（D-08） |
| `ILayerFile`/`.lyr`、`ESRI.style` | 样式 JSON（§6） |
| `IRasterRenderer`（拉伸/分类/唯一值） | 后端 rio-tiler 渲染参数（波段/拉伸/色带/表达式） |
| `IFeatureRenderer`、标注 | OpenLayers 样式函数 + 声明式样式 JSON |
| `ShapefileWorkspaceFactory`、`IWorkspaceFactory`（34 个文件） | pyogrio / GeoJSON / GeoPackage |
| `Geoprocessor`（Clip/Buffer/Intersect/Select/RasterCalculator/ExtractByMask/MosaicToNewRaster/Zonal） | rasterio / shapely / geopandas / numpy（见 04、01 的 F-GIS） |
| `IEngineEditor` 编辑命令 | OL `Draw/Modify/Snap/Select/Translate` + 命令栈（§5） |
| `IExport`（导出地图） | 前端画布合成 + 后端 PDF（§7） |
| 闭源 `DVCom*` | 不再需要 |

## 2. 坐标系策略

- **数据保持原生 CRS 存储**，不在导入时强制重投影（保护精度）；导入时读取并记录 CRS（含 CGCS2000 / UTM 带 / WGS84）。
- **显示统一 EPSG:3857**（切片由后端实时重投影），小区几何入库同时存 **原生 CRS 的 GeoJSON**，另存 WGS84 的 bbox 供空间过滤。
- 前端用 `proj4` 注册所需 CRS（来自后端 `GET /crs/{code}`，pyproj 提供定义），**不要在前端硬编码 EPSG 定义**。
- 面积/长度量测以**原生投影坐标系（米制）**或椭球面算法计算；小区面积以后端 shapely 计算为准，前端仅显示。
- 无底图默认（O-11）：地图背景用中性色；可选在线底图需 key，设置里配置。

## 3. 影像导入流水线（F-PRJ-05）

```
选择文件(路径) → 校验(可读/CRS/波段/尺寸/nodata) → 复制或链接到工作区(可选)
   → 转 COG(GDAL: tiled + DEFLATE/ZSTD + 内部overview) → 统计(min/max/百分位) → 缩略图
   → 登记 Dataset(元数据入库) → 通知前端
```

- 全程在 `import` Job 里，**不阻塞界面**；失败给人话（如"该文件没有地理参考，请先做空间配准"）。
- 默认**复制到工作区**（保证工作区可整体拷贝/备份）；大文件可选"仅引用外部路径"，但需在元数据里记录并检测丢失。
- 多波段、多光谱（如 MS600、5 波段 RedEdge）要保留**波段名/中心波长**；与观测的传感器配置联动。
- 支持输入：GeoTIFF/COG、IMG、PNG/JPG(+tfw/世界文件)、点云 TXT/LAS/LAZ（点云走独立通道，P1 提供预览）、Excel/CSV。

## 4. 切片服务

`GET /tiles/{dataset}/{z}/{x}/{y}.png?bands=3,2,1&rescale=0,0.3&colormap=viridis&nodata=0&expr=(b5-b3)/(b5+b3)`

- `bands`：波段组合（对应旧"波段选择"）；`rescale`：拉伸范围，前端的"最小最大/百分比/标准差"由统计值换算；`colormap`：单波段色带；`expr`：波段表达式（NDVI 等指数的**即时预览**，对应旧"波段运算"的预览）。
- 输出 256/512 PNG（带 alpha）；缓存头 + 参数哈希；JPEG 用于纯 RGB 提速。
- 大图首屏：依赖 COG overview；**不允许**为了显示而全图读入内存。
- 性能验收见 02 §8（Spike 实测）。

## 5. 矢量与小区编辑（F-PLT-04）

数据流：`GET /plots?observation=…` 得 GeoJSON → 前端 `VectorSource` → 编辑 → `POST /plots:batch`（事务）。

- **交互**：绘制（多边形/矩形/旋转矩形——小区常为矩形，旋转矩形很实用）、修改顶点、整体移动、删除、**捕捉**（Snap 到其他小区边/顶点）、框选/点选、批量属性编辑、复制/阵列生成（按行列数/间距生成小区网格，高效建模板）。
- **命令栈**：每个编辑动作封装为可撤销命令（`undo/redo`），与快速访问栏联动；保存时一次性提交，失败整体回滚。
- **校验**（保存前，后端权威）：几何有效、面积阈值、同观测内**重叠检测**、编码唯一；告警允许用户选择忽略。
- **小区编码**：新建时由后端按规则生成（06 §4），前端只显示；规则变化不影响已生成编码。
- **自动标注结果**进入"待确认图层"（半透明），用户确认后并入小区图层，避免直接污染数据。
- 属性表（AG Grid）与地图**双向选择联动**；字段类型/必填/字典值来自后端元数据。

## 6. 图层与样式

样式用**声明式 JSON**，随图层保存在工作区库中（替代 `.lyr`/`.mxd`）：

```json
// 栅格（交给切片服务）
{ "kind": "raster", "bands": [3,2,1], "rescale": [0,0.3], "opacity": 1 }
{ "kind": "raster", "band": 1, "colormap": "viridis", "rescale": [0,8] }

// 矢量
{ "kind": "vector", "mode": "single",      "stroke": "#2c7", "fill": "#2c72", "width": 1.5 }
{ "kind": "vector", "mode": "categorized", "field": "variety", "palette": "tab20" }
{ "kind": "vector", "mode": "graduated",   "field": "LAI", "classes": 5, "method": "quantile", "ramp": "YlGn" }
{ "kind": "vector", "label": { "field": "plot_code", "minZoom": 18 } }
```

- 品种分布图、病虫害分析图（F-SEL-05/06）就是"小区图层 + 分类/分级样式"，**不再依赖预制 tif**。
- 内置色带与分级方法（等间距/分位数/自然断点）；图例由样式自动生成，同时供专题图导出使用。

## 7. 专题图输出 v1（F-MAP-EXP-01，决策 D-08）

范围：**固定版式** + 导出 PNG/PDF，**不做版面编辑器**。

- 版式元素：标题、副标题、地图框、图例、比例尺、指北针、图名/制图人/日期、可选边框；A4/A3 横纵、DPI（150/300）。
- 实现：
  1. 前端按目标像素尺寸重绘地图（OL 官方"高分辨率导出"思路：改 `pixelRatio`/`size` → 等 `rendercomplete` → 取 canvas）。
  2. 图例/比例尺/指北针用 SVG/Canvas 绘制到同一画布，合成 PNG。
  3. 需要 PDF 时，把 PNG + 元信息 `POST /export/map` 交后端用 reportlab 生成（保证中文字体嵌入）。
- 模板：v1 提供 3–4 套内置版式（JSON 描述元素位置与样式），为后续版面编辑器/模板管理（P2）留好数据结构。
- 注意：旧 60 条 `.mxd` 模板（`T_BIZ_MXDTEMPLATE`）**无法转换**，不迁移。

## 8. 地图交互工具清单（P0）

漫游、放大/缩小（框选）、全图、前/后视图（视图历史栈）、缩放至 100%（像素 1:1）、转到坐标、信息查询（Identify：栅格像元值/矢量属性）、点选/框选要素、距离/面积量测、图层树（显隐/顺序/透明度/缩放至图层/移除）、影像渲染（波段/拉伸/色带）、矢量渲染与标注、属性表、影像信息/波段信息。P1：卷帘（`prerender/postrender` 裁剪）、鹰眼（`OverviewMap`）、投影设置。

## 9. 点云查看（F-GEO-13，P1）

- 叶长/叶宽/叶倾角输入是 TXT 点云（XYZ[+RGB]）。查看器用 three.js，后端先**降采样**（体素/随机）并转二进制（`Float32Array`），避免把整份 TXT 送到前端。
- 叠加算法结果（叶片分割着色、叶长折线），点击叶片显示指标。
- 大点云方案（Potree/八叉树）后置，首版限制点数。

## 10. 风险与取舍

- **旋转/任意 CRS 的正射影像**在 EPSG:3857 重投影时会有重采样，精度敏感的量测一律回到原生 CRS 计算。
- **前端 OL 渲染大量小区**（数千多边形）可用 WebGL 矢量层（`ol/layer/WebGLVector`）；先用普通矢量层，超过阈值再切换。
- 编辑与撤销栈要与"保存事务"解耦，防止崩溃丢编辑——增加**草稿自动保存**（本地临时 GeoJSON）。

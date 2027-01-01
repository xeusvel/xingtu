# 星图 · 架构说明

本文给想读代码或参与开发的人一个全局地图。普通用户请先看根目录 `README.md` 和 `使用说明.txt`。

## 编程语言与技术栈

| 语言 / 技术 | 版本（开发与构建环境） | 用在哪里 |
| --- | --- | --- |
| Python | 3.12.x（64 位） | 应用主体、界面、解码、编辑、批量、测试与构建工具 |
| PySide6-Essentials / shiboken6 | 6.12.1（Qt 6.12.1） | `xingtu/ui/` 的窗口、控件、自绘图形、本地套接字（QtNetwork） |
| Pillow | 12.3.0 | 常见图片、编辑、保存、PDF 输出 |
| pypdfium2 | 5.15.2 | PDF / PDF 兼容 AI 页面渲染 |
| psd-tools | 1.28.0 | PSD / PSB 合并预览与内嵌缩略图 |
| pillow-heif | 1.9.0 | HEIC / HEIF（注册为 Pillow opener） |
| rawpy（LibRaw） | 0.28.0 | 相机 RAW 解码 |
| resvg-py | 0.5.0 | SVG 与 CAD SVG 栅格化 |
| pycadkit（导入名 `cadkit`） | 0.5.8 | DWG / DXF 读取并生成 SVG |
| OpenImageIO | 3.2.3.0 | HDR（Radiance `.hdr`）与 EXR（OpenEXR `.exr`）解码 |
| NumPy | 2.3.5 | rawpy 像素数组；HDR/EXR 的浮点像素与色调映射 |
| C#（.NET Framework 4.8，Windows 自带 csc） | C# 5 | `shell_ext/src/` 的 Explorer 缩略图 COM 处理程序与开发探针 |
| PowerShell | Windows PowerShell / PowerShell 7 | `tools/*.ps1`、`shell_ext/*.ps1` 构建与管理员注册脚本 |
| Inno Setup | 6.7.4 | `packaging/xingtu.iss` → 安装包 |
| PyInstaller | 6.22.3 | 打包独立 Windows 绿色目录 / 可执行文件 |
| JSON + 本地文件 | — | 设置、缩略图缓存、关联备份、静默重命名历史 |

**没有使用**：Web 前端框架（React/Vue 等）、JavaScript/TypeScript 应用代码、Electron、.NET 应用主体、
Java、Go、数据库、服务端或云服务。Qt 的 C++ 实现、resvg/cadkit 的 Rust 实现、PDFium 的 C++ 实现
属于第三方库内部，不是星图自有代码。

### 自有代码规模（0.5.0 统计，不含第三方库/字体/测试样本）

| 部分 | 文件数 | 约行数 |
| --- | ---: | ---: |
| Python 运行时 + 界面（`xingtu/`，其中 `ui/` 约 1.26 万行） | 30 | 19,173 |
| Python 工具（`tools/`） | 12 | 1,669 |
| Python 测试（`tests/`） | 17 | 11,569 |
| C#（`shell_ext/src/`） | 4 | 1,961 |
| PowerShell 脚本 | 4 | 405 |
| Inno Setup 脚本 | 1 | 163 |

测试共 **434 项**（15 个 `test_*.py`），分布见 [`TESTING.md`](TESTING.md)。

### 整体分层

```text
┌──────────────────────────── 表现层（xingtu/ui/，依赖 PySide6）────────────────────────────┐
│ MainWindow · WelcomePage · GalleryPage · ViewerPage · Filmstrip · Crop/Adjust/Batch/       │
│ Settings/Convert/Info 对话框 · theme/icons/widgets                                        │
└───────────────────────────────┬──────────────────────────────────────────────────────────┘
                                │ 直接调用（小工具） / QRunnable + Signal（耗时解码）
┌───────────────────────────────▼──── 核心层（无 Qt 依赖，可在无窗口下运行）────────────────────┐
│ config → media（扫描/排序/筛选）                                                          │
│ rendering（按格式分发解码 + 探针 + 缩略图） ← Pillow / psd-tools / pypdfium2 / heif /      │
│                                                rawpy / resvg / cadkit / OpenImageIO        │
│ animation（动图元数据与帧） · imaging（编辑与保存） · batch（批量转换/重命名）            │
│ settings（JSON 设置） · associations（注册表/备份） · single_instance · thumbnail_cli     │
└───────────────────────────────┬──────────────────────────────────────────────────────────┘
                                │
┌───────────────────────────────▼──── Windows 平台与数据 ────────────────────────────────────┐
│ HKCU\Software\XingTu + HKCU ProgID/OpenWith/Capabilities；UserChoice 只读不改              │
│ 可选：shell_ext（C# COM，HKLM 需管理员；安装脚本 install_admin.ps1；调用 XingTu --thumb）   │
│ %LOCALAPPDATA%\XingTu：settings.json、cache/、associations/、rename_history.json 等       │
└──────────────────────────────────────────────────────────────────────────────────────────┘
```

## 关键数据流

### 打开一个文件夹

1. `MainWindow.open_folder` → `media.scan_folder` 读取当前层文件，按 `config` 的格式集合过滤，
   生成 `MediaItem`（路径、扩展名、种类、大小、修改时间）。
2. `GalleryPage` 只创建占位卡片；`ThumbnailTask`（QRunnable）在后台调用
   `rendering.render_thumbnail / render_quality_thumbnail`，结果转成 `QPixmap` 回填；滚动到视口才加载。
3. 排序/搜索在内存里对 `MediaItem` 列表做过滤，不重新读盘；缩略图缓存位于 `%LOCALAPPDATA%\XingTu\cache`。

### 查看一张图/文档

1. `ViewerPage.set_items(items, index)` 设置当前列表与 `FilmstripWidget`，`_load_current()` 递增
   `generation` 并提交 `_MediaLoadTask`。
2. 任务内先 `rendering.probe_media`（尺寸/页数/是否有 alpha），再按类型加载：
   - `KIND_IMAGE`：Pillow；HDR/EXR → `hdr_formats`（OpenImageIO → 自动曝光/高光压缩 → SDR）；
     SVG → resvg；RAW → rawpy；DWG/DXF → cadkit→SVG→resvg；
     动图额外 `animation.probe_animation`，再按 `ANIM_MAX_SIDE` 加载首帧；
   - `KIND_PSD`：Pillow 合并预览（大 PSD 快路径）或 psd-tools 合成；
   - `KIND_PDF` / `KIND_AI`：pypdfium2 按页渲染，`PDF_RENDER_MAX_SIDE` 限制清晰度；
   超过限制的 RAW/CAD/SVG/HDR/EXR 以 `max_side=2600` 约束首开内存。
3. 结果转 `QImage` 回主线程；`ImageCanvas` 自绘（缩放/平移/旋转/棋盘格/边框）；动图帧通过
   定时器与滑块控制；文档页面由 `_go_page` 重新提交加载。
4. `generation` 不匹配的结果直接丢弃，用户快速连续翻页不会出现旧图覆盖新图。

### HDR / EXR 的预览与只读策略

- `hdr_formats.py` 用 OIIO `ImageBuf` 读 `spec`（探针）与 `get_pixels(FLOAT)`（解码）；先按通道名/alpha
  通道选出 RGB(A)，清理 NaN/Inf/负值，再在**线性光**里缩小到目标尺寸（查看器 2600 / 缩略图 ≤360），
  然后做自动曝光（几何平均亮度映射到 18% 灰）+ 亮度保持的 extended Reinhard 高光压缩 + sRGB
  传递函数，输出普通 RGB/RGBA PIL 图。查看器、缩略图、缩略图条、`--thumb`、右键转换共用它。
- 单张上限 40 MP（保护内存；8K equirect 33.5 MP 仍可读）；Deep EXR 给出明确不支持提示。
- HDR/EXR 的 `MediaItem.is_hdr` 为真、`editable` 为假；查看器隐藏旋转/裁剪/调整按钮与右键“裁剪”，
  `_rotate/_request_edit/_save_rotation_copy` 也拒绝执行；右键“转换格式/复制图片/图片信息”仍可用。
这样不会把浮点高动态范围在编辑/保存 SDR 时悄悄丢掉。

### 单张快速查看、定位与拖出

- `MainWindow._single_file_mode` 标记查看器是否来自单张文件（`open_target` / `_open_single_file` /
  拖入单文件 / 第二实例传文件）。“返回”按钮和 `Esc` 在单张模式下关闭主窗口；从文件夹网格进入时
  仍回网格并选中当前项。`_rebuild_for_theme` 会保留该模式，`ViewerPage.set_back_mode` 同步按钮
  文案（“退出” / “返回”）和 tooltip。`_request_back` 在用户确认放弃旋转后清零 `_rotation`，
  避免 `closeEvent` 二次询问。
- 快捷键：`Ctrl+Return`（主键盘）与 `Ctrl+Enter`（小键盘）都触发 `_reveal_current`，发出
  `reveal_requested(item)`；右键菜单的同一动作显示 `Ctrl+Enter`。
- 拖出：`ImageCanvas` 在**适合窗口**时把左键按下/移动转为 `drag_out_requested`；放大到可平移时
  普通左键仍平移，`Alt`+左键才拖出。`ViewerPage._build_drag_mime_data` 用原文件 URL（旋转未保存时
  写当前画面的临时 PNG 到 `%TEMP%/xingtu-drag-*`）并附带当前 `QImage` 位图；`_start_drag_out` 用
  `QDrag.exec(CopyAction)` 交给 OLE / Photoshop 等软件，并设置缩略拖影。`shutdown()` 清理临时目录。

### PDF 分页条

- `ViewerPage._build_pdf_page_bar` 在动图条同一位置构建 `QFrame#pdfPageBar`（`theme.CANVAS_*` 令牌，
  浅/深主题一致）：上一页/下一页按钮、`QSlider#pdfPageSlider`、可输入的 `QLineEdit#pdfPageInput`
  与 “/ N 页” 标签；多页文档时显示，其余情况由 `_update_page_buttons` 隐藏。
- 滑块 `valueChanged → _on_pdf_slider_changed` 只更新输入框的显示并启动 `_pdf_slider_timer`
  （140ms 单次防抖）；`sliderReleased → _on_pdf_slider_released` 立即提交。`_jump_to_pdf_page` 只设置
  `_page_index` 并走原有 `_load_current()`（后台渲染 + `generation` 丢弃过期结果）。拖动期间
  `_update_page_buttons` 不会把滑块/输入框倒回旧页；`_load_current` 会停止旧定时器。
- 页码输入在 `returnPressed` 与 `editingFinished` 提交：`QIntValidator(1, 999999)` 允许输入越界数字，
  提交时钳制到 1..page_count；空/非数字恢复当前页。输入框只在本页生效，不会触发批量或写 PDF。
- `PageUp` / `PageDown` 与两个箭头仍调用 `_go_page(delta)`；`_go_page` 现在走同一个
  `_jump_to_pdf_page`。测试见 `test_ui_core.test_pdf_paging` 与 `test_pdf_pager_is_hidden_for_images`。

### 编辑/转换/批量

- 旋转只改 `ViewerPage._rotation` 并在内存里生成旋转后的 `QImage`；“保存副本”用 `imaging.rotate_image`
  和 `imaging.save_image` 写新文件，主窗口重新扫描并打开副本。
- 右键“转换格式” → `ConvertDialog`（目标格式 + JPG/WebP 质量）→ 系统保存对话框 →
  `imaging.save_image`（JPG/PNG/WebP/BMP/TIFF/GIF）或 `imaging.save_pdf`（单页 PDF，透明底合成白底）。
- 批量转换/重命名都先在内存生成计划（实时预览/冲突检查），执行时使用临时文件名与回滚策略；
  重命名历史可供当次窗口撤销。

### 主题切换

1. `SettingsDialog._on_apply` 保存 `theme_mode`。
2. `MainWindow._rebuild_for_theme(mode)` 隐藏并销毁旧窗口，按新 `theme` token 重建完整 UI；查看器、
   缩略图条、对话框都在新 token 下重新创建；随后恢复当前文件夹/查看项。
3. 自绘控件（棋盘格、欢迎插画、导航按钮）直接读取 `theme` 模块 token；QSS 通过 `$TOKEN` 渲染。

## 设计目标

1. **本地、轻量、可控**：没有网络/账号/广告/遥测代码；所有解码都在本机完成。
2. **解码与界面分离**：`rendering.py`、`animation.py`、`imaging.py`、`batch.py`、`associations.py`
   不导入 Qt，可用标准库 `unittest` 直接测试；界面层在 `xingtu/ui/`。
3. **失败要可解释**：面向用户的错误是中文字符串（`MediaRenderError` 等），单个坏文件不拖垮
   文件夹、批量或整个窗口。
4. **可逐步加格式**：所有“支持哪些扩展名”的事实来自 `xingtu/config.py`，关联、扫描、设置、
   文件过滤器都从它推导。
5. **平台边界清晰**：Windows 10/11 x64 是目标平台；资源管理器缩略图扩展是独立的可选组件。

## 运行时入口

`run_xingtu.py` 只调用 `xingtu.app.main()`；入口顺序很重要：

1. `--thumb <input> <output-png> <max-side>`：无头缩略图 CLI，**在导入/启动 Qt 之前**处理，
   供资源管理器缩略图处理程序调用；不创建 QApplication。
2. `--register-defaults` / `--register-types`：无界面注册文件关联；读取
   `SettingsStore().load().default_extensions`（为空时使用全部格式）。
3. 设置 Windows 身份（AppUserModelID 等）并创建 `QApplication`。
4. 单实例守卫（`single_instance.py`）：先尝试把 `argv[1:]` 发给已有实例；成功则直接退出；
   否则启动本地套接字监听。
5. 创建 `MainWindow`，进入事件循环。第二个实例发送的路径由已有窗口接收并打开、置前。

## 模块职责

| 模块 | 职责 |
| --- | --- |
| `xingtu/config.py` | 版本、格式集合（图片/HDR/现代图片/RAW/CAD/PSD/AI/PDF）、扩展名徽标、`ALL_EXTENSIONS`、文件过滤器、数据目录 |
| `xingtu/media.py` | `MediaItem`、`scan_folder`、排序、筛选、`kind_for_suffix`；不依赖 Qt |
| `xingtu/rendering.py` | `probe_media` / `load_media` / `render_thumbnail` / `render_quality_thumbnail`；Pillow 常见图片、HEIF 注册、psd-tools（PSD/PSB）、pypdfium2（PDF/AI）、resvg（SVG）、cadkit+resvg（DWG/DXF）、rawpy（RAW）、OpenImageIO（HDR/EXR，经 `hdr_formats`）；返回 PIL Image 与 `MediaInfo`（含 `is_hdr`） |
| `xingtu/hdr_formats.py` | OpenImageIO 读取 Radiance HDR / OpenEXR；通道选择、NaN/Inf 清理、线性光缩小、自动曝光、extended Reinhard、sRGB 映射；不依赖 Qt |
| `xingtu/animation.py` | GIF / APNG / 动态 WebP 的元数据与帧解码、帧数/内存预算；不依赖 Qt |
| `xingtu/imaging.py` | 旋转、裁剪、缩放、保存副本、`save_pdf`、预计大小、无冲突命名；纯 PIL |
| `xingtu/batch.py` | 批量转换计划/执行、重命名模板解析与执行/撤销；纯 Python + PIL |
| `xingtu/associations.py` | HKCU 注册表后端（可注入内存后端做测试）、ProgID/OpenWith/Capabilities、按格式子集注册、旧式默认值备份/恢复、`get_status` 诊断 |
| `xingtu/settings.py` | `AppSettings` dataclass + JSON 持久化；`default_extensions` 只保留已知格式 |
| `xingtu/single_instance.py` | 每用户 `QLocalServer`/`QLocalSocket`；换行分帧 JSON；异步消息信号 |
| `xingtu/thumbnail_cli.py` | `--thumb` 的无头实现；只写 PNG，不启动窗口 |
| `xingtu/ui/theme.py` | 中性浅/深两套调色板（`LIGHT_PALETTE`/`DARK_PALETTE`）、QSS、`apply_theme`、`set_mode` |
| `xingtu/ui/widgets.py` | 通用按钮/工具按钮、Toast、Spinner、ElidedLabel 等 |
| `xingtu/ui/main_window.py` | 主窗口：侧边栏、内容栈、文件夹页、设置入口、查看器切换、单实例目标打开、主题重建 `_rebuild_for_theme` |
| `xingtu/ui/welcome.py` | 欢迎页与自绘黑白插画 |
| `xingtu/ui/gallery.py` | 缩略图网格、异步缩略图加载、搜索/排序、右键菜单、批量选择 |
| `xingtu/ui/viewer.py` | 查看器：`ImageCanvas` 自绘（缩放/平移/旋转/棋盘格/拖出）、顶部栏、底栏、动图控制条、PDF 分页条（滑块/页码输入）、底部缩略图条、右键菜单、复制/转换/信息、滚轮翻图、快捷键（含 `Ctrl+Enter`） |
| `xingtu/ui/filmstrip.py` | 底部水平缩略图条；异步缩略图、当前项高亮、自动滚动、滚轮横向滚动 |
| `xingtu/ui/crop_dialog.py` / `adjust_dialog.py` / `batch_dialog.py` | 裁剪、调整/压缩、批量处理对话框 |
| `xingtu/ui/settings_dialog.py` | 卡片式设置：外观、浏览、默认打开格式（含“更多格式”折叠）、资源管理器缩略图（UAC 入口）、存储、关于 |
| `xingtu/ui/convert_dialog.py` | 转换格式选择（JPG/PNG/WebP/BMP/TIFF/GIF/PDF）与 JPG/WebP 质量 |
| `xingtu/ui/info_dialog.py` | 图片信息卡片（由 `viewer._image_info_rows()` 组装数据） |
| `xingtu/ui/icons.py` | 内联 SVG 图标库与品牌图标 |
| `shell_ext/` | .NET Framework 4.8 的 `IThumbnailProvider`；`--thumb` 调用星图；`install_admin.ps1` 写 HKLM；`register.py` 仅开发用 HKCU 探测 |

## 查看器关键路径

- `ViewerPage.set_items(items, index)`：保存当前文件夹的可见列表、设置 `FilmstripWidget`、加载当前项。
- `_MediaLoadTask`（QRunnable）在后台线程调用 `rendering.probe_media/load_media`，结果经
  `_LoadSignals` 回到 UI 线程；`generation` 计数丢弃过期结果。
- 图片/动图 → `ImageCanvas`；文档（PDF/AI）按页渲染；PSD/PSB 合成预览。
- 旋转：修改 `_rotation` 并把已旋转 QImage 交给画布；底栏旋转按钮/`R`/`Shift+R` 触发。
  未保存旋转在切换、返回、关闭前都会确认（`_confirm_discard_rotation`）。
- 滚轮：`ImageCanvas.wheelEvent` 普通滚轮发出 `navigate_requested(±1)`，由
  `_on_canvas_wheel → _go_next/_go_previous` 处理；两方法使用取模循环，箭头按钮/键盘 ←→ 共用。
  `Ctrl+滚轮` 仍调用 `zoom_by`。缩略图条自己的滚轮事件用于横向滚动。
- 右键：`ImageCanvas.contextMenuEvent` → `_show_image_context_menu`；菜单由
  `_build_image_context_menu` 生成（测试可通过 `_exec_image_menu` 注入选择）。
- 复制：`_copy_current_image` 把 `_canvas.image()`（当前显示方向/动画帧）写入剪贴板；`Ctrl+C` 用
  `QShortcut` 注册。转换：`_convert_current_image` 用 `ConvertDialog` + `QFileDialog`，保存副本
  后发 `copy_saved`，主窗口重新扫描并打开新文件。
- 主题切换：主窗口在设置应用后重建界面（`_rebuild_for_theme`），查看器随之重建；查看器内颜色
  在构建时取 `theme.CANVAS_*` 等 token，自绘棋盘格按 `theme.current_mode()` 缓存。

## 格式支持扩展点（新增一种格式时）

1. 在 `config.py` 把扩展名加入对应的格式集合（`IMAGE_EXTENSIONS` / `PSD_EXTENSIONS` / …），并在
   `EXT_BADGES` 加显示名；分类集合（`EXTRA_IMAGE_EXTENSIONS`、`RAW_EXTENSIONS`、`CAD_EXTENSIONS`）
   决定设置页分组。
2. 若需要新的解码器，在 `rendering.py` 的 `probe_media` / `load_media` / `render_thumbnail`
   增加分支与专用解码函数（保持无 Qt、返回 PIL Image，错误为 `MediaRenderError`）。
3. 若是动图/文档类型，在 `animation.py` 或 `config.DOCUMENT_KINDS` / 查看器里登记对应逻辑。
4. 更新 `tests/test_extra_formats.py`（或相应测试）与 `README`/`使用说明`；运行全量测试。
5. `associations.py` 的扩展名映射与设置页格式标签都从 `config` 推导（`PSB` 归入 PSD ProgID，
   新图片/CAD 归入 `XingTu.Image`）；通常无需再手抄映射。如果新增独立 ProgID，需要同步
   `PROGID_LABELS`、`packaging/xingtu.iss` 的 `[Registry]` 与关联测试。

当前特殊渲染函数：
- `hdr_formats.probe_hdr / load_hdr / render_hdr_thumbnail`：OpenImageIO；`.hdr`、`.exr`；40 MP 上限、Deep 检测、自动曝光 + 高光压缩；
- `_probe_svg/_render_svg`：读取 `width/height/viewBox`，必要时 resvg 以目标宽度栅格化；
- `_probe_raw/_load_raw_image`：rawpy/LibRaw，缩略图优先 `extract_thumb`，大图 `half_size`；
- `_probe_cad/_render_cad`：cadkit → SVG（白底）→ resvg → PIL；探针按 1200px 基准渲染；
- `_read_psd_meta`：手动解析 PSD/PSB 头（PSB 使用 8 字节节长度），避免为探针初始化 psd-tools；
- `render_quality_thumbnail`：PSD 有合并预览时优先 Pillow 快路径，否则回退 psd-tools 缩略图/合成。

## 主题与样式

- 所有颜色集中在 `theme.LIGHT_PALETTE` / `DARK_PALETTE`；两套均为中性灰阶（`R=G=B`），只有
  品牌图标保留橙色。
- QSS 用 `$TOKEN` 占位符、`theme._stylesheet()` 渲染；查看器旧有的 `variant="dark"` 按钮/工具条
  现在绑定到 `CANVAS_*` 主题变量，所以浅色主题下自动变为浅底深字。
- 自绘控件（欢迎插画、棋盘格、导航按钮）随主题读取 token；欢迎插画为黑白。
- 主题切换由 `SettingsDialog._on_apply` 保存后，主窗口 `_rebuild_for_theme` 执行；不做半套
  刷新的“热替换”，避免控件状态不一致。

## 数据与隐私

- 数据目录：`%LOCALAPPDATA%\XingTu`（可由环境变量 `XINGTU_DATA_DIR` 覆盖，测试用）。
  - `settings.json`、`cache/`、`associations/`（注册前备份与状态）、`rename_history.json` 等。
- 所有解码使用 Python 库（Pillow、pypdfium2、psd-tools、pillow-heif、rawpy、resvg、cadkit、OpenImageIO），
  不调用网络；`rendering.py` 没有网络导入。
- 文件关联只写 HKCU 下星图自己的键与 `OpenWithProgids`/`Capabilities` 中属于星图的值；不写
  `UserChoice`/`UserChoiceLatest`，不删除其他程序的键。用户勾选子集时，取消勾选会清理星图
  自己添加的 OpenWith/Capabilities 值，并按备份恢复旧式默认值。
- 资源管理器扩展需要写 HKLM（HKCU 的 CLSID 不会被 Explorer 缩略图宿主采用）；这是可选、
  显式 UAC 的动作。

## 资源管理器缩略图扩展

- `shell_ext/src/XingTu.ShellExt.cs`：COM 类 `{B1C9AB4F-7953-4015-B99B-93FAF7654C5E}`，
  实现 `IThumbnailProvider` + `IInitializeWithStream/Item/File`；优先在进程内通过
  `XingTu.exe --thumb` 生成 PNG，结果写 `%LOCALAPPDATA%\XingTu\shell_thumbs` 缓存。
- `install_admin.ps1`：管理员安装/卸载；写 HKLM CLSID、星图 ProgID 的 ShellEx、扩展级与
  SystemFileAssociations 槽位（若已有不同处理程序则保留）、备份到 `%LOCALAPPDATA%\XingTu\shell_ext`。
- 设置页“资源管理器缩略图”提供启用（UAC）/移除/刷新；当前只覆盖 PSD/AI/PDF，不改普通图片的
  系统原生缩略图。最终 Explorer 显示仍受系统版本与安全策略影响，属于可选/实验功能。

## 构建与发布

- `tools/install_wheels.py`：从 PyPI 拉取固定版本 wheel 到 `.deps`（Pillow、numpy、PySide6-Essentials、
  shiboken6、pypdfium2、psd-tools、pillow-heif、rawpy、resvg-py、pycadkit、OpenImageIO、PyInstaller 等）。
- `tools/build_app.ps1`：PyInstaller `--windowed` → `dist/XingTu`；复制 `shell_ext` 运行时文件；
  需 `XINGTU_PYTHON` 或 PATH 上的 Python 3.12 x64。
- `packaging/xingtu.iss`：Inno Setup 6 脚本；安装包不签名。
- 发布物：`release/XingTu-Setup-*.exe`、`release/XingTu-*-portable.zip`、`SHA256SUMS.txt`。
  这些二进制不提交进源码仓库，而是作为 GitHub Releases 附件发布。

## 不变量与测试钩子

- `rendering.py` / `animation.py` / `imaging.py` / `batch.py` / `associations.py` 不得导入 Qt；
  测试可在无 QApplication 环境下运行它们。
- `config.ALL_EXTENSIONS` 必须无重复；`associations.ALL_EXTENSIONS` 与之一致。
- 查看器/主窗口测试依赖 `viewer._canvas`、`_info`、`_current_pil`、`_items`、`_build_image_context_menu`
  等内部命名；重构时同步更新 `tests/test_viewer_actions.py` 与 `tests/test_ui_core.py`。
- 回归命令与范围见 [`TESTING.md`](TESTING.md)。

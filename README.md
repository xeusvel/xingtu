# 星图 XingTu

> **把每一帧，收进星河。**
>
> 一款安静、轻量、本地运行的 Windows 看图软件。开源、无广告、不联网；图片只在这台电脑上处理。

![星图查看器（浅色主题）](docs/screenshots/03_viewer_light.png)

**当前版本：0.7.0** · Windows 10/11 x64 · 星图自身代码采用 [MIT License](LICENSE)

> 星图是一个独立的个人开源项目，与 2345 看图王、Adobe、Autodesk 等公司没有关联；文中提到的
> 其他软件名称仅用于说明兼容范围。

## 0.7.0 更新：PDF 分页条

- **PDF 专用分页条**（与 GIF 动图条同一套深/浅主题视觉）：左侧上一页/下一页，中间是可拖动滑块，
  右侧是“第 [页码] / N 页”的手动输入框。
- **滑块翻页**：拖动滑块时页码框实时同步，松手立即翻到对应页；程序化/单步变化有 140ms 防抖，
  连续拖动时以最后选择的页为准。翻页仍逐页渲染，不会把整本 PDF 预载进内存。
- **手动输入页码**：在页码框中输入页码后按 Enter 跳转（点别处失焦也会提交）；超出范围自动取最近
  有效页，空输入恢复当前页；输入框只接收数字。
- 保留 `PageUp` / `PageDown` 与分页条两侧箭头；单页 PDF 与图片/动图会自动隐藏 PDF 分页条。
- 新增截图 `15_pdf_pager_light.png`；测试总数 **434**（新增 PDF 分页条对图片隐藏的测试，并扩展
  滑块、页码输入、越界/空输入、松手提交与箭头按钮的分页测试）。

## 0.6.0 更新：更顺手的查看、定位与拖出

- **单张打开快速查看**：从资源管理器双击、拖入单个文件或“打开一张图片”进入查看器时，左上角按钮变为
  **“退出”**；点它或按 `Esc` 会**直接关闭星图**，不再先回到文件夹网格。从文件夹网格双击图片进入的查看
  仍显示“返回”，回到网格并选中当前图片。
- **`Ctrl+Enter` 打开文件所在位置**：在查看器里直接定位资源管理器中的当前文件（主键盘 Enter 与小键盘
  Enter 均可）；右键菜单里也显示了这个快捷键。
- **把当前图片直接拖到 Photoshop 等软件**：适合窗口时按住图片直接拖出；放大后按住 `Alt` 拖动。
  拖出时提供原文件路径（PS 可直接打开 PSD/RAW/EXR 等）和当前画面位图；若旋转尚未保存，会生成当前
  画面的临时 PNG，退出星图时自动清理。缩略图、查看器画面和缩放状态不受影响。
- 新增 7 项测试（共 **433 项**），覆盖单张退出/网格返回、`Ctrl+Enter`、拖出 MIME、旋转临时 PNG、
  适合窗口直接拖出、放大后普通拖动仍平移、`Alt+拖动` 拖出。

## 0.5.0 更新：HDR / EXR

- 新增 **HDR（Radiance `.hdr`）与 OpenEXR（`.exr`）** 支持，用 OpenImageIO 解码。
- HDR/EXR 是线性浮点高动态范围图像：读取后自动曝光、压缩高光并做 sRGB 显示映射，
  避免高光直接截断成死白；缩略图、查看器、底部缩略图条、`--thumb` 共用同一套映射。
- HDR/EXR 为**只读**：可查看、复制、转换格式；不提供旋转 / 裁剪 / 调整，避免把动态范围
  在不知情的情况下丢掉。右键“转换格式”会导出普通 SDR 文件（JPG/PNG/WebP/…）。
- 支持 `.hdr` / `.exr` 的 EXR 通道：RGB/RGBA、单通道灰度、半精度/浮点、常见压缩与 tiled/mipmap；
  自动清理 NaN/Inf/负值；过大的 EXR 会给出内存保护提示。
- 默认打开格式增至 **35 种**；HDR/EXR 在设置的“更多格式 → HDR / 3D 渲染”里（旧版本保存的勾选会保留）。

## 为什么做星图

很多看图软件功能齐全，但广告、弹窗、登录和云端功能也一起塞了进来。星图只保留看图和轻量整理
真正需要的东西：

- **打开文件夹就能看**：缩略图网格、搜索、排序、最近打开、拖放文件/文件夹。
- **看图体验顺手**：滚轮翻图并在首尾循环、Ctrl+滚轮缩放、拖动平移、全屏、左右旋转 90°、裁剪、
  调整尺寸/压缩、另存副本；适合窗口时可以把图片**直接拖到 Photoshop 等软件**，`Ctrl+Enter` 定位文件。
- **动图逐帧看**：GIF / APNG / 动态 WebP 支持播放/暂停和逐帧滑块；底部缩略图条可以快速切换。
- **PDF 翻页顺手**：PDF 分页条带上一页/下一页、可拖动滑块和页码输入（Enter 跳转），保留
  `PageUp` / `PageDown`。
- **格式够用**：除常见图片外，支持 HDR/EXR、PSB、DWG/DXF（CAD）、HEIC/HEIF、AVIF、JP2、SVG、TGA、DDS、
  相机 RAW（CR2/CR3/NEF/ARW/DNG/ORF/RW2/RAF）、PSD、PDF 和 PDF 兼容 AI，共 **35 种扩展名**。
- **右键菜单**：打开所在位置（`Ctrl+Enter`）、转换格式（JPG/PNG/WebP/BMP/TIFF/GIF/PDF）、裁剪、复制图片
  （Ctrl+C）、图片信息。
- **批量处理**：批量转换、批量重命名（有预览，可在当次窗口内撤销）。
- **浅色 / 深色中性界面**：设置、文件夹、查看器、弹窗全部跟随主题；只有应用图标保留一点橙色。
- **只开一个窗口**：重复打开星图或在资源管理器里打开图片时，复用已有主窗口并置前。
- **默认格式自由勾选**：35 种格式可逐项勾选，只对选中的格式注册为“打开方式”；取消勾选会恢复旧式默认值。
- **可选的资源管理器缩略图**：为 PSD / AI / PDF 提供星图缩略图（需要一次管理员权限确认）。
- **本地处理**：没有网络代码、没有遥测、没有账号、没有广告，也没有视频模块。

## 界面截图

| 浅色查看器 | 深色查看器 |
| --- | --- |
| ![浅色查看器](docs/screenshots/03_viewer_light.png) | ![深色查看器](docs/screenshots/09_viewer_dark.png) |
| **图片右键菜单** | **转换格式** |
| ![右键菜单](docs/screenshots/13_context_menu_light.png) | ![转换格式](docs/screenshots/11_convert_light.png) |
| **图片信息** | **设置（浅色）** |
| ![图片信息](docs/screenshots/12_image_info_light.png) | ![设置](docs/screenshots/05_settings_light.png) |
| **HDR 环境贴图（自动曝光 / 只读）** | **欢迎页（浅色）** |
| ![HDR 环境贴图](docs/screenshots/14_viewer_hdr_light.png) | ![欢迎页](docs/screenshots/01_welcome_light.png) |
| **PDF 分页条（滑块 + 手动输入页码）** | |
| ![PDF 分页条](docs/screenshots/15_pdf_pager_light.png) | |

更多截图（欢迎页、文件夹、动图、深色设置、图标预览等）见 [`docs/screenshots/`](docs/screenshots/)。

## 支持格式（35 种扩展名）

| 类别 | 扩展名 | 说明 |
| --- | --- | --- |
| 常见图片 | JPG / JPEG / JPE / JFIF / PNG / WebP / GIF / BMP / TIF / TIFF / ICO | GIF、APNG、动态 WebP 支持逐帧播放；其余静图可旋转、裁剪、调整、转换 |
| 现代图片 | HEIC / HEIF / AVIF / JP2 / TGA / DDS | 静图；可旋转、裁剪、转换 |
| **HDR / EXR** | **HDR / EXR** | 用 OpenImageIO 解码；自动曝光 + 高光压缩映射为 SDR；**只读**（可切换、复制、转换格式；不提供旋转/裁剪/调整） |
| 矢量图 | SVG / SVGZ | 按当前大小渲染；可缩放、旋转、转换 |
| 相机 RAW | CR2 / CR3 / NEF / ARW / DNG / ORF / RW2 / RAF | LibRaw 解码，使用相机白平衡 |
| Photoshop | PSD / PSB | 显示合并预览；只读，可转换/批量导出 |
| PDF | PDF | 多页查看；分页条支持滑块、手动输入页码（Enter 跳转）、`PageUp` / `PageDown`；只读，可转换当前页 |
| Illustrator | AI | 仅 PDF 兼容保存的文件；只读 |
| CAD | DWG / DXF | 用开源 CAD 引擎读取并矢量渲染；可旋转、转换 |
| 视频 | MP4 / MKV / MOV 等 | **不内置视频模块**，请用系统默认播放器打开 |
| 暂不支持 | 多帧 HEIC/AVIF、OFD、Deep/multi-part EXR、HDR10/OCIO 专业色彩管理 | 欢迎在 Issues 里提出需求 |

> 默认打开格式：Windows 11 的 `UserChoice` 由系统保护，需要你在“默认应用”里确认一次。
> 星图只修改自己的 ProgID / OpenWith / Capabilities，并按你勾选的格式应用；不会静默接管所有格式。

## 下载与安装

安装包和绿色版会发布在本仓库的 **[Releases](https://github.com/xeusvel/xingtu/releases)** 页面：

- `XingTu-Setup-0.7.0.exe` —— 安装版（约 66.0 MB）
- `XingTu-0.7.0-portable.zip` —— 绿色版（解压即用，约 101.9 MB）
- `SHA256SUMS.txt` —— 校验和

> 当前安装包**没有购买数字签名证书**，Windows 可能提示“Windows 已保护你的电脑”。
> 点“更多信息 → 仍要运行”即可。安装版/绿色版内含的第三方组件许可见
> [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)，许可证全文见 [`licenses/`](licenses/)。

**系统要求**：Windows 10/11 64 位，约 300 MB 磁盘空间；不支持 Windows 7/8、32 位系统或 ARM。
**卸载**：Windows 设置 → 应用 → 已安装的应用 → 星图。卸载不会删除你的原始图片；
缓存与设置位于 `%LOCALAPPDATA%\XingTu`，卸载时一并清理。

面向普通用户的详细中文说明书见 [`使用说明.txt`](使用说明.txt)。

## 快速上手

1. 打开星图，默认在欢迎页。点“打开文件夹”，或把图片文件夹拖进窗口。
2. 双击缩略图看大图。**滚轮向下 = 下一张，向上 = 上一张**；到最后一张后继续向下会回到第一张
   （第一张向上会到最后一张）。左右箭头按钮和键盘 `←` / `→` 同样循环。
   从资源管理器双击图片（或“打开一张图片”）进入的查看，左上角是“退出”；按 `Esc` 或点它会直接关闭星图。
3. 缩放：**Ctrl+滚轮**、底部的缩放按钮，或 `+` / `-` / `0` / `1`；双击画面在“适合窗口”和 100% 间切换。
4. 看大图时点右键：**打开图片所在位置 / 转换格式… / 裁剪 / 复制图片 / 图片信息**。
   `Ctrl+C` 直接把当前画面复制到剪贴板；`Ctrl+S` 保存旋转后的副本；`Ctrl+Enter` 在资源管理器里定位文件。
5. **拖到其他软件**：适合窗口时按住图片直接拖到 Photoshop 等软件；放大后按住 `Alt` 拖动。
   未旋转时拖出原文件（PSD/RAW/EXR 等由 PS 原生打开），旋转未保存时拖出当前画面的临时 PNG。
6. **PDF**：拖动底部滑块选择页码（松手翻页），或在“第 [ ] / N 页”输入页码后按 Enter 跳转；
   `PageUp` / `PageDown` 和两侧箭头仍可逐页翻。
7. 动图：底部控制条可播放/暂停，并拖动滑块逐帧查看。
8. 右上角“设置”（`Ctrl+,`）：主题、底部缩略图条、动图自动播放、默认打开格式（“更多格式”
   可展开 HEIC/AVIF/SVG/RAW 等）、资源管理器缩略图、缓存与关于。
9. 批量：主界面“批量处理”，支持批量转换与批量重命名。

### 快捷键

| 场景 | 按键 | 作用 |
| --- | --- | --- |
| 全局 | `Ctrl+,` | 打开设置 |
| 文件夹 | `Ctrl+O` / `Ctrl+Shift+O` | 打开文件夹 / 打开单个文件 |
| 文件夹 | `Ctrl+F` / `F5` | 搜索 / 刷新 |
| 文件夹 | `Enter` / `Ctrl+A` | 打开所选 / 全选 |
| 查看 | `←` / `→` | 上一张 / 下一张（循环） |
| 查看 | 滚轮 | 上一张 / 下一张（循环；注意不要停在缩略图条上） |
| 查看 | `Ctrl+滚轮` / `+` `-` `0` `1` | 缩放 / 放大 / 缩小 / 适合 / 100% |
| 查看 | 双击画面 | 适合窗口 ↔ 100% |
| 查看 | `R` / `Shift+R` | 右转 90° / 左转 90° |
| 查看 | `Ctrl+C` | 复制当前显示的图片到剪贴板 |
| 查看 | `Ctrl+S` | 保存旋转后的副本 |
| 查看 | `Ctrl+Enter` | 在资源管理器中定位当前文件（主键盘/小键盘 Enter 均可） |
| 查看 | 适合窗口时拖动图片 / 放大后 `Alt`+拖动 | 把当前图片拖到 Photoshop 等软件 |
| 查看 | 鼠标右键 | 打开位置 / 转换格式 / 裁剪 / 复制图片 / 图片信息 |
| 查看 | `F11` / `Esc` | 全屏切换 / 退出全屏；单张打开时再按 `Esc` 退出星图，从文件夹进入时返回网格 |
| 查看（PDF） | 拖动时用滑块 / 松手 | 选择页码并翻页（页码框实时同步） |
| 查看（PDF） | 页码框输入 + `Enter` | 跳转到指定页；越界取最近有效页，空输入恢复当前页 |
| 查看（PDF） | `PageUp` / `PageDown` | 上一页 / 下一页（与两侧箭头相同） |

在底部缩略图条上滚轮是横向滚动缩略图，不翻图；点击缩略图可直接切换。

## 开发架构与编程语言

**一句话**：星图是一个 **Python 3.12 + PySide6（Qt 6）** 的 Windows 桌面应用；图像/文档解码
放在不依赖 Qt 的纯 Python 核心层；资源管理器缩略图扩展用 **C# / .NET Framework 4.8**；
构建与安装脚本用 **PowerShell**，安装包用 **Inno Setup**。没有 Web 前端、没有服务端、没有数据库。

### 用到的语言与技术

| 语言 / 技术 | 用在哪里 | 说明 |
| --- | --- | --- |
| **Python 3.12** | 应用主体、界面、解码、编辑、批量、测试、构建工具 | 代码量最大的一部分；类型标注 + 标准库 `unittest` |
| **PySide6 6.12 / Qt 6.12** | 界面层 `xingtu/ui/` | QtWidgets + 自绘 `QPainter`（查看器画布、欢迎页插画、缩略图条）；QtNetwork 用于单实例本地套接字 |
| **Pillow 12.3** | 常见图片/动图、编辑、保存 | 旋转、裁剪、缩放、JPG/PNG/WebP/BMP/TIFF/GIF、PDF 输出 |
| **pypdfium2 5.15 / PDFium** | PDF、PDF 兼容 AI 页面渲染 | 只读多页查看 |
| **OpenImageIO 3.2.3** | HDR / EXR 解码 | 读取 Radiance `.hdr` 与 OpenEXR `.exr`（半精度/浮点、RGB/RGBA、tiled/mipmap）；Apache-2.0 |
| **psd-tools 1.28** | PSD / PSB 合成预览与内嵌缩略图 | 大 PSD 有 Pillow 快路径 |
| **pillow-heif 1.9** | HEIC / HEIF | 通过 Pillow opener 注册 |
| **rawpy 0.28 + LibRaw** | 相机 RAW（CR2/CR3/NEF/ARW/DNG/ORF/RW2/RAF） | 缩略图优先用内嵌预览，大图半尺寸解码 |
| **resvg-py 0.5（Rust resvg）** | SVG/SVGZ 与 CAD 的矢量栅格化 | 按需渲染为透明/白底位图 |
| **pycadkit 0.5.8（Rust）** | DWG / DXF 读取并生成 SVG | 之后交给 resvg 出图 |
| **NumPy 2.3** | rawpy 像素数组 | 随 rawpy 使用 |
| **C# 5 / .NET Framework 4.8** | `shell_ext/` 资源管理器缩略图处理程序 | COM `IThumbnailProvider`，Windows 自带 `csc.exe` 编译 |
| **PowerShell** | `tools/build_app.ps1`、`tools/build_installer.ps1`、`shell_ext/install_admin.ps1` | 构建、UAC 提权、注册表安装/卸载与验证 |
| **Inno Setup 6** | `packaging/xingtu.iss` | 生成 `XingTu-Setup-*.exe`（安装器本身未签名） |
| **PyInstaller 6.22** | 打包 `dist/XingTu/` 绿色目录 | 把 Python、PySide6 与解码库一起封进 Windows 可执行文件 |
| **JSON + 本地文件** | 设置、缓存、关联备份、重命名历史 | 存放在 `%LOCALAPPDATA%\XingTu`；没有数据库/云服务 |

> 不使用：JavaScript / TypeScript / 前端框架、Electron、Java、Go、C++ 自有代码、SQL 数据库、后端服务。
> 第三方库内部的实现语言（如 Qt 的 C++、resvg/cadkit 的 Rust、PDFium 的 C++）不计入星图自有代码。

### 分层结构

```
用户
  │
run_xingtu.py  →  xingtu/app.py（入口）
      ├─ 无头 CLI：--thumb、--register-defaults、--register-types（不启动 Qt）
      ├─ SingleInstance（QLocalServer，本地套接字：每用户一个主窗口）
      └─ MainWindow（PySide6）
             ├─ WelcomePage / GalleryPage / FolderPage / Filmstrip / ViewerPage
             ├─ Crop / Adjust / Batch / Settings / Convert / Info 对话框
             └─ theme 调色板、icons、widgets（统一浅色/深色与中性视觉）
                           │ Signal/Slot + QRunnable/QThreadPool 后台任务
────────────────────────── 核心层（不导入 Qt，可无界面测试）──────────────────────────
  config.py / media.py      格式识别、扫描、排序、筛选
  rendering.py              图片/RAW/SVG/CAD/PSD/PSB/PDF/AI 解码 + 缩略图
  animation.py              GIF/APNG/动态 WebP 帧解析与预算
  imaging.py                旋转/裁剪/缩放/保存/PDF 输出
  batch.py                  批量转换、重命名计划/执行/撤销
  settings.py / associations.py / single_instance.py / thumbnail_cli.py
────────────────────────── 平台与数据 ──────────────────────────
  Windows 注册表 HKCU（ProgID、OpenWith、Capabilities）＋ 关联备份/恢复
  可选 Explorer 缩略图扩展（C# COM；HKLM 需管理员；调用 XingTu.exe --thumb）
  %LOCALAPPDATA%\XingTu：settings.json、缩略图缓存、关联备份、重命名历史
```

### 关键设计取舍

- **界面与核心解耦**：`rendering.py`、`animation.py`、`imaging.py`、`batch.py`、`associations.py`
  不导入 Qt——所以 `--thumb` 可以脱离窗口运行（供资源管理器缩略图扩展调用），核心逻辑可以用普通
  `unittest` 测试，不必启动桌面。
- **格式清单只在一处定义**：`config.py` 是扩展名、格式分类、徽标、文件过滤器的唯一来源；
  扫描、设置页、默认关联与 UI 都从它推导，新增格式不会出现多处遗漏。
- **按需解码 + 后台任务**：图片读取、缩略图、动图帧、PDF 页面在 `QThreadPool` 里完成，结果通过
  Signal 回到 UI；`generation` 计数丢弃过期结果，快速翻页不会串图；坏文件只显示错误态，不影响其他项。
- **主题用 token 而不是散落颜色**：`theme.py` 的 `LIGHT_PALETTE` / `DARK_PALETTE` 驱动 QSS 与自绘颜色；
  切换主题时重建主窗口与查看器，避免半套刷新。
- **Windows 集成保持显式**：文件关联只写星图自己的 HKCU 键，不改 `UserChoice`；取消勾选会清理星图
  添加的项并按备份恢复旧式默认值。Explorer 缩略图是**独立可选组件**（C# COM + 管理员脚本），
  不随主程序自动注册。
- **本地数据最小化**：设置/缓存/备份全部在 `%LOCALAPPDATA%\XingTu`，无网络、无遥测、无账号；
  私人格式组件（例如 RAW、CAD、HEIC）也只在本机解码。
- **产品边界清晰**：不做视频模块、不做云同步/账号、不做 PSD 图层或 CAD 图元编辑；把复杂度留在
  看图和轻量整理上。视频评估与决策见 `docs/REQUIREMENTS.md`。

### 代码规模（0.7.0，不含第三方库、字体与测试样本）

| 部分 | 文件数 | 约行数 |
| --- | ---: | ---: |
| Python 应用主体（`xingtu/`，其中 `ui/` 约 1.26 万行） | 30 | 19,173 |
| Python 开发/构建工具（`tools/`） | 12 | 1,669 |
| Python 测试（`tests/`，434 项） | 17 | 11,569 |
| C# 资源管理器缩略图扩展（`shell_ext/src/`） | 4 | 1,961 |
| PowerShell 构建/安装脚本 | 4 | 405 |
| Inno Setup 安装脚本 | 1 | 163 |

更细的模块职责、查看器关键路径、格式扩展步骤、主题/关联/单实例实现见
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)。

## 从源码运行

环境：**Windows 10/11 x64**、**Python 3.12 x64**。不需要 Visual Studio；资源管理器缩略图扩展
另需 .NET Framework 4.8（Windows 10/11 通常自带）。

```powershell
# 1. 在项目根目录安装固定版本的依赖到 .deps（从 PyPI 下载，约 140 MB）
python tools\install_wheels.py

# 2. 运行
python run_xingtu.py
```

- `xingtu/__init__.py` 会自动把项目内的 `.deps` 加入 `sys.path`，无需手动设 `PYTHONPATH`。
- 如果你的 `python` 不在 PATH 上，可以给后续命令显式指定解释器；`tools/build_app.ps1`
  支持环境变量 `XINGTU_PYTHON`（指向 `python.exe`）。
- PyPI 暂时不可达时，`tools/install_wheels.py` 会重试并缓存 wheel 到 `vendor/wheels/`；
  重新运行会复用缓存。

### 运行测试

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
$env:QT_QPA_FONTDIR = 'C:\Windows\Fonts'
$env:XINGTU_UI_FONT = 'DengXian'
python -m unittest discover -s tests -p 'test_*.py'
```

当前测试套件共 **434 项**（渲染、新格式、HDR/EXR、PDF 分页条、编辑、批量、动图、界面、关联、单实例、滚轮翻图、Ctrl+Enter、拖出等），
在本机全部通过；测试说明见 [`docs/TESTING.md`](docs/TESTING.md)。
GUI 测试在离屏模式下运行，不需要真实桌面；部分字体/图形细节以 Windows 字体为准。

### 构建 Windows 程序

```powershell
# 生成 dist\XingTu（PyInstaller 打包，约 256 MB）
powershell -ExecutionPolicy Bypass -File tools\build_app.ps1

# 可选：生成 Inno Setup 安装包到 release\XingTu-Setup-*.exe
# 需要本机装有 Inno Setup 6（ISCC.exe）；脚本默认查找 tools\inno\app\ISCC.exe，
# 可用 tools\fetch_innoextract.py 下载并准备工具，或修改 packaging\xingtu.iss 的路径。
powershell -ExecutionPolicy Bypass -File tools\build_installer.ps1
```

- 构建前请先执行 `tools\install_wheels.py`，并确保 `python` 指向安装好依赖的 3.12 x64 解释器
  （或设置 `$env:XINGTU_PYTHON = 'C:\path\to\python.exe'`）。
- 构建出的 `dist\XingTu\shell_ext\` 会带上资源管理器缩略图扩展；扩展不是自动注册的。
- 重新生成界面截图：`python tools\capture_screens.py`（离屏运行，依赖 `artifacts\demo_gallery`；
  可用 `XINGTU_CAPTURE_DEMO` 指定其他演示文件夹）。
- 需要重新编译资源管理器扩展时，运行 `shell_ext\build.ps1`（使用 Windows 自带的 .NET Framework
  4.8 C# 编译器），再把 `shell_ext\bin\XingTu.ShellExt.dll` 复制到 `shell_ext\`。

## 项目结构

```
xingtu/                    应用源码（内部包名 xingtu，界面品牌为“星图”）
  config.py                版本、格式识别、数据目录与常量
  media.py                 文件夹扫描、排序、筛选
  rendering.py             图片/RAW/SVG/CAD/PSD/PSB/PDF/AI 解码与缩略图（无 Qt）
  animation.py             GIF/APNG/动态 WebP 帧解析（无 Qt）
  imaging.py               旋转、裁剪、缩放、保存、PDF 导出
  batch.py                 批量转换与重命名（可撤销）
  associations.py          Windows 默认应用、OpenWith、备份/恢复
  settings.py              JSON 设置存储
  single_instance.py       单实例本地套接字
  thumbnail_cli.py         无头 --thumb 缩略图 CLI（供 Explorer 扩展调用）
  app.py / __main__.py     程序入口
  ui/                      PySide6 界面：主窗口、欢迎页、文件夹、查看器、动图条、
                           裁剪/调整/批量/设置/转换/信息弹窗、主题与图标
shell_ext/                 可选的资源管理器缩略图处理程序（C# / .NET Framework 4.8）
packaging/xingtu.iss       Inno Setup 安装脚本
tests/                     unittest 测试与测试样本（434 项）
tools/                     依赖安装、构建、测试、截图、演示画廊等工具
docs/                      架构、测试、截图与开发文档
assets/                    图标与勾选/箭头等界面资源
```

更多架构说明见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)；需求与实现对照见
[`docs/REQUIREMENTS.md`](docs/REQUIREMENTS.md)（不含任何个人数据或本机路径）。

## 开源许可

- **星图自己的源代码**：以 **MIT License** 发布，全文见 [`LICENSE`](LICENSE)。你可以在保留版权与
  许可声明的前提下自由使用、修改、分发、再发布，包括商业用途。
- **第三方组件**：安装包/绿色版内含 Python、PySide6/Qt（LGPLv3）、PDFium（BSD/Apache）、
  Pillow、psd-tools、pillow-heif、rawpy/LibRaw、resvg、pycadkit、numpy 等。它们保留各自许可证；
  完整清单、源码链接与义务说明见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)，
  许可证全文在 [`licenses/`](licenses/)。
- 特别注意：`pillow-heif` 的二进制 wheel 含 **GPLv2** 组件（如 libx265），PySide6/Qt 为
  **LGPL-3.0**。**再分发安装包/绿色版**时请保留声明与 `licenses/`，并遵守相应许可证
  （包含提供第三方对应源码的义务）。如果你只需要 MIT 许可的自有源码，不下载/再分发
  二进制安装包即可。
- 仓库中不包含微软雅黑字体、不包含任何账号密钥或本机用户数据；演示图片由脚本生成。

## 隐私

- 星图没有网络功能、遥测、账号、广告或云同步；打开/编辑/转换都在本机完成。
- 设置、缩略图缓存、批量重命名历史、文件关联备份位于 `%LOCALAPPDATA%\XingTu`；
  不会上传，也不会在卸载后保留。
- 编辑类操作默认另存副本；覆盖原图需要再次确认；批量重命名可预览、当次可撤销。

## 已知限制与边界

- **视频不是本项目功能**：星图专注看图，不内置视频播放、逐帧或转格式；视频请用系统默认播放器
  （查看器右上角“用默认程序打开”）。
- **不提供**：云同步、账号、AI 修图、插件系统、图片删除/移动管理、PSD 特殊图层编辑、CAD 图元编辑/测量。
- **CAD**：DWG/DXF 由 `cadkit` 读取并渲染为图纸；复杂字体/外部参照/动态块与 AutoCAD 显示可能有差异。
- **RAW**：支持依赖 LibRaw 的相机型号库；新发布相机可能暂不支持。
- **PSB/PSD**：显示合并预览；超大文件首次打开会较慢。
- **HDR / EXR**：显示的是自动曝光 + 高光压缩后的 **SDR 预览**，不是 HDR10 输出，也不做 OCIO/ACES
  专业色彩管理；HDR/EXR 只读（不提供旋转/裁剪/调整），右键转换会导出 SDR 格式；单张上限约
  4000 万像素，暂不支持 Deep EXR 与多 part EXR。
- **拖到其他软件**：适合窗口时可直接拖动图片（放大后 `Alt`+拖动）；旋转未保存时交付当前画面的
  临时 PNG，否则交付原文件并附带当前画面位图。目标软件能否打开原格式（如 HDR/EXR/RAW/PSD）取决于
  对方；临时文件会在退出星图时清理。
- **PDF 分页条**：页码滑块/输入只改变当前页，PDF 仍逐页按需渲染（不预载全书）；超大或复杂页面
  翻页时可能有短暂加载。页码输入接受数字，越界会取最近有效页，空输入恢复当前页。
- **资源管理器缩略图扩展**：处理程序（PSD/AI/PDF）本身已验证可生成缩略图；管理员注册（HKLM）后的
  Explorer 最终显示需要在目标机器上点一次 UAC 并实测，当前没有在所有系统版本上做端到端保证。
- **安装包未签名**：SmartScreen 可能提示；安装器在部分受限/特殊环境可能无法启动，此时请用绿色版。
- **Windows 11 默认应用**：受 `UserChoice` 保护，需要用户确认；星图不会绕过系统保护。
- **测试范围**：434 项自动测试在 Windows 11 x64 上通过；没有在 Windows 10、ARM 或 32 位上做完整回归。
- 动图暂不支持旋转/裁剪；编辑类按钮只对普通静态图片开放。

## 贡献与反馈

欢迎 Issue、Pull Request、格式建议和 bug 报告。报告时尽量说明：**在哪个步骤、期待什么、实际
发生了什么、你的 Windows 版本**。不需要会写代码也能反馈。

- 开发/贡献说明见 [`CONTRIBUTING.md`](CONTRIBUTING.md)。
- 版本更新记录见 [`CHANGELOG.md`](CHANGELOG.md)。
- 本项目使用普通 Windows 路径与 Python 标准库构建；不依赖 DeepSeek Harness 或任何私有服务。

## 致谢

感谢所有开源组件与维护者：Python、Qt/PySide6、Pillow、pdfium/pypdfium2、psd-tools、pillow-heif、
rawpy/LibRaw、resvg、cadkit、numpy、PyInstaller，以及 LibreDWG、psd-tools 等项目的测试样本。
没有这些开放的工作，星图不会存在。

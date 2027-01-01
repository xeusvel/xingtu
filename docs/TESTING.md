# 测试与验证

## 环境

- Windows 10/11 x64；Python 3.12 x64。
- 依赖在项目根目录 `.deps`：先执行 `python tools\install_wheels.py`。
- 测试使用标准库 `unittest`（不是 pytest）；无需真实桌面或键盘鼠标操作。

## 运行全部测试

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
$env:QT_QPA_FONTDIR = 'C:\Windows\Fonts'
$env:XINGTU_UI_FONT = 'DengXian'
$env:XINGTU_DATA_DIR = (Join-Path $PWD 'tests\_tmp_test_data')  # 可选：隔离设置/缓存
python -m unittest discover -s tests -p 'test_*.py'
```

当前基线：**434 tests OK**（Windows 11 x64，约 126 秒）。测试会在结束后清理自己创建的
`tests/_tmp_*` 目录；如果中断，可手动删除这些临时目录（不要删 `tests/fixtures/`）。

字体：GUI 测试优先用 `artifacts/fonts/Deng.ttf`，否则回退到 `C:\Windows\Fonts` 的等线
（`DengXian`）。字体只影响排版测量，不影响解码/逻辑断言。

## 测试分布

| 文件 | 覆盖 |
| --- | --- |
| `tests/test_core_media.py` | 格式识别、扫描、排序、筛选、文件大小、设置 |
| `tests/test_rendering.py` | 常见图片/PDF/PSD 解码、EXIF 方向、缩略图、`--thumb`、错误消息 |
| `tests/test_extra_formats.py`（12） | HEIC、AVIF、JP2/TGA/DDS、SVG/SVGZ、DXF、DWG、PSB、RAW（样本存在时）、损坏文件、PDF 输出、扩展名识别 |
| `tests/test_hdr_formats.py`（10） | Radiance `.hdr` / OpenEXR `.exr` 探针与解码、真实 tiled EXR、RGBA/灰度、自动曝光与高光压缩单调性、NaN/Inf/负值清理、40MP 上限、损坏文件、HDR→PNG 保存、只读属性 |
| `tests/test_animation.py` | GIF/APNG/WebP 帧解析、帧时长、循环、预算限制、损坏动图 |
| `tests/test_imaging.py` | 旋转、裁剪、缩放、保存、预计大小、命名、PDF 输出细节 |
| `tests/test_batch.py` / `test_batch_dialog.py` | 批量转换、重命名模板/冲突/撤销、批量对话框 |
| `tests/test_editor_dialogs.py` | 裁剪/调整对话框交互与数值校验 |
| `tests/test_ui_core.py`（18） | 主窗口、欢迎页、文件夹、命名、主题/布局、确认、导航；从网格返回仍回网格、单张快速查看返回直接关闭窗口、旋转放弃只询问一次；PDF 分页条滑块/页码输入/越界与空输入/松手提交/箭头按钮，图片不显示分页条 |
| `tests/test_viewer_features.py` | 动图查看、逐帧滑块、缩略图条、PSD 4096 路径、滚轮（缩略图条横向）、异步加载 |
| `tests/test_viewer_actions.py`（23） | 浅/深查看器画布、显式旋转按钮、右键菜单、动作转发、Ctrl+C、复制旋转后像素、格式对话框、PNG/PDF 转换、错误后缀、图片信息、滚轮循环翻图、Ctrl+滚轮缩放、箭头按钮循环、打开 PSB/DWG/DXF/SVG/HEIC/HDR/EXR、HDR/EXR 只读与转 SDR；`Ctrl+Enter` 定位、拖出原文件 MIME、旋转后临时 PNG、退出清理、适合窗口拖出、放大后平移与 `Alt`+拖动 |
| `tests/test_settings_theme.py` | 调色板中性化、主题切换、设置卡片/多格式勾选/“更多格式”折叠、默认关联按钮、shell 扩展状态/管理员调用 |
| `tests/test_associations.py`（64） | ProgID 映射、OpenWith/Capabilities/备份/恢复、按子集注册、取消勾选清理/恢复旧式默认、状态诊断 |
| `tests/test_single_instance.py` | 本地套接字通知、无服务端时返回失败、监听/消息传递 |

## 测试样本与来源

- 大多数 `tests/fixtures/` 文件由 `tests/make_samples.py` 与 `tests/fixtures/animation/build_fixtures.py`
  生成；`tests/fixtures/extra/` 的来源与许可说明见 `tests/fixtures/extra/README.md`。
- RAW 的真实文件验证样本不提交进仓库：如果 `artifacts/fmt_probe/sample_canon_400d1.cr2`
  存在，`test_raw_when_sample_available` 会运行；否则该测试自动跳过。CI/新克隆的仓库没有这个
大文件是正常的，其他 433 项测试仍应全部通过。
- 没有真实相机的 RAW 时，损坏 RAW 的友好错误路径仍会被测试覆盖。
- 0.6.0 新增 7 项：`test_ui_core` 的单张返回退出、未保存旋转只询问一次；
  `test_viewer_actions` 的 `Ctrl+Enter`、拖出原文件 MIME、旋转临时 PNG/清理、适合窗口左键拖出、
  放大后普通拖动仍平移且 `Alt`+拖动拖出。测试用 `_FakeDrag` 捕获 QDrag 设置，避免在离屏测试中
  进入原生 OLE 拖放循环。
- 0.7.0：`test_ui_core` 新增 PDF 分页条对图片隐藏 1 项，并扩展 `test_pdf_paging` 覆盖滑块选页、
  程序化滑块防抖、页码输入 `setText + Enter`、越界 999 钳制的有效页、空输入恢复、松手立即提交与
  上一页按钮；总数 433→434。PDF 页面渲染仍在后台线程，测试用 `wait_until` 等 `not is_loading()`。
- HDR/EXR：`tests/fixtures/extra/sample.hdr` 是 OpenImageIO 生成的 Radiance 渐变（线性 0.02–20），
  `sample.exr` 是真实 tiled/mipmap EXR（OpenEXR test images）；同时用 OIIO 在测试内生成 RGBA/灰度 EXR。
  Poly Haven 的真实天空 HDRI 仅用于 `docs/screenshots/14_viewer_hdr_light.png` 的界面验证，不提交进仓库。

## 窗口/冻结版 QA

`xingtu/qa.py` 提供一个在 `XINGTU_QA_DIR` 指向的目录里运行的端到端自测入口（`XINGTU_QA_FOLDER`
指定演示图片文件夹；`XINGTU_DATA_DIR` 隔离设置）。用 PyInstaller 构建出 `dist/XingTu/XingTu.exe`
后，可以这样跑：

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
$env:QT_QPA_FONTDIR = 'C:\Windows\Fonts'
$env:XINGTU_UI_FONT = 'DengXian'
$env:XINGTU_QA_DIR = (Join-Path $PWD 'artifacts\qa_final')
$env:XINGTU_QA_FOLDER = (Join-Path $PWD 'artifacts\demo_gallery')
$env:XINGTU_DATA_DIR = (Join-Path $PWD 'artifacts\qa_final\data')
& .\dist\XingTu\XingTu.exe
# 结束后查看 artifacts\qa_final\qa_report.json
```

演示文件夹可用 `python tools\make_demo_gallery.py` 生成。2026-12 的 0.5.0 构建在本机跑过
42 项冻结版 QA 检查（全部通过）和双进程单实例验证；该结果属于发布前的人工验收记录，不在
仓库测试里自动运行。

冻结版新格式解码可以用无头 CLI 单独验证（不启动窗口）：

```powershell
.\dist\XingTu\XingTu.exe --thumb <输入文件> <输出.png> 320
# 例：tests\fixtures\extra\sample.psb、sample_line.dwg、sample_plan.dxf 等
```

## 没有自动验证的事项

- **Inno Setup 安装器的真实安装/卸载**：在隔离测试环境里，安装器启动即退出（环境限制），
  所以没有自动化“实机安装 → 快捷方式 → 卸载”结果；安装包编译、`innoextract` 内容校验做了。
- **资源管理器缩略图扩展的 Explorer 最终显示**：处理程序直接调用（PSD/PDF/AI 出图）和注册表
  路径排查通过；HKLM 注册后的 Explorer 实测需要在目标机上点一次 UAC 后人工确认。
- **Windows 10**：没有做独立回归；目标环境是 Windows 11 x64。
- **真实相机 RAW 覆盖面**：用一份公开 CR2 样本验证了链路；不覆盖所有相机型号。
- **超大规模 CAD / PSD / 动图**：有尺寸/帧数预算与错误路径，但没有做穷尽式压力测试。

## 性能参考（0.5.0 解码路径）

- 289 MB、7040×22028 PSD：`probe_media` 约 0.0 秒 / 22 MB；`load_media(max_side=4096)`
  约 1.52 秒 / 1.4 GB 峰值（旧实现约 34 秒 / 10.9 GB）；信息栏显示原始 7040×22028。
- 公开 Canon CR2（约 10.9 MB）：probe 约 0.05 秒，缩略图约 0.09 秒，800px 限制加载约 0.47 秒。
- 完整测试时间取决于机器；本机约 80 秒（含 GUI 离屏测试）。
- HDR / EXR：本机 1024×512 Poly Haven HDRI `probe` 约 0.1 秒、自动曝光 + 映射约 0.05 秒；
  真实 512×512 tiled EXR 解码 + 映射约 0.02 秒。OpenImageIO 会整幅解码浮点像素，单张上限约 40 MP。

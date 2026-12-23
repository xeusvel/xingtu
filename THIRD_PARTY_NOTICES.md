# 第三方组件与许可声明

**星图自己的源代码**（`xingtu/`、`shell_ext/src/`、`tools/`、`tests/`、`packaging/` 等）以
**MIT License** 发布，全文见根目录 [LICENSE](LICENSE)。

为了让星图能够打开更多格式、显示界面和打包成 Windows 程序，安装包 / 绿色版以及本仓库的
构建环境使用了下列第三方组件。它们**各自保留原许可证**；本仓库的 MIT 许可不覆盖这些组件。
完整的许可证文本保存在 [`licenses/`](licenses/) 目录中（每个组件一个子目录；少数组件在
许可证文本中已列出其内置依赖）。

> 说明：这不是法律意见。这里尽力列出实际随安装包/绿色版分发的组件；如果你发现遗漏或
> 需要调整，提 Issue 即可。源码仓库本身不包含第三方二进制（`licenses/` 是许可证文本），
> 第三方组件由 `tools/install_wheels.py` 从 PyPI 下载固定版本用于构建。

## 随安装包 / 绿色版分发的运行时组件

| 组件 | 版本 | 用途 | 许可证 | 源码 / 主页 |
| --- | --- | --- | --- | --- |
| Python | 3.12.14 | 运行时（PSF 许可证） | PSF-2.0 | https://www.python.org/ |
| PySide6-Essentials / shiboken6（Qt 6.12.1） | 6.12.1 | 界面与窗口（QtCore/QtGui/QtWidgets/QtNetwork） | LGPL-3.0-only（也可选 GPL-2.0-only / GPL-3.0-only / Qt 商业许可）；本次按 LGPL-3.0 分发 | https://doc.qt.io/qtforpython-6/ · https://code.qt.io/ |
| pypdfium2 + PDFium / 内置库 | 5.15.2 | PDF / AI 页面渲染 | BSD-3-Clause、Apache-2.0 及内置依赖许可（见 `licenses/pypdfium2/`） | https://github.com/pypdfium2-team/pypdfium2 |
| psd-tools | 1.28.0 | PSD / PSB 解析与合并预览 | MIT | https://github.com/psd-tools/psd-tools |
| Pillow | 12.3.0 | 图片解码 / 编码、PDF 输出 | MIT-CMU / HPND（见 `licenses/Pillow-LICENSE.txt`） | https://python-pillow.org/ |
| pillow-heif | 1.9.0 | HEIC / HEIF 解码 | **源码 BSD-3-Clause；官方二进制 wheel 因内置基础库按 GPLv2 分发**。内置库：libheif（LGPLv3）、libde265（LGPLv3）、libx265（GPLv2）等，详见 `licenses/pillow-heif/LICENSES_bundled.txt` | https://github.com/bigcat88/pillow_heif |
| rawpy | 0.28.0 | 相机 RAW 解码（封装 LibRaw） | MIT；LibRaw：LGPL-2.1 / CDDL（见 `licenses/rawpy/LICENSE.LibRaw`） | https://github.com/letmaik/rawpy · https://www.libraw.org/ |
| resvg-py | 0.5.0 | SVG 与 CAD SVG 栅格化（Rust `resvg`） | MIT（`licenses/resvg-py/LICENSE`）；resvg 本体为 MPL-2.0 | https://pypi.org/project/resvg-py/ · https://github.com/linebender/resvg |
| pycadkit（导入名 `cadkit`） | 0.5.8 | DWG / DXF 图纸读取并生成 SVG | MIT OR Apache-2.0（见 `licenses/pycadkit/`） | https://cadkit.org/ · https://github.com/TNYCL/cadkit |
| OpenImageIO | 3.2.3.0 | HDR（Radiance `.hdr`）与 EXR（OpenEXR `.exr`）解码；内置 OpenEXR/Imath/libtiff/libjxl 等 | Apache-2.0（见 `licenses/OpenImageIO/LICENSE.md`；内置依赖许可见 `THIRD-PARTY.md`） | https://openimageio.org/ · https://github.com/AcademySoftwareFoundation/OpenImageIO |
| numpy | 2.3.5 | rawpy 与 HDR/EXR 的浮点像素处理 | BSD-3-Clause | https://numpy.org/ |
| attrs | 26.1.0 | psd-tools 依赖 | MIT | https://www.attrs.org/ |
| packaging | 26.4 | 构建与打包 | Apache-2.0 OR BSD-2-Clause | https://github.com/pypa/packaging |
| pefile | 2024.8.26 | PyInstaller 依赖 | MIT | https://github.com/erocarrera/pefile |
| altgraph | 0.17.5 | PyInstaller 依赖 | MIT | https://altgraph.readthedocs.io/ |
| pywin32-ctypes | 0.2.3 | PyInstaller 依赖（Windows） | BSD-3-Clause | https://github.com/enthought/pywin32-ctypes |
| setuptools | 84.2.1 | PyInstaller 依赖 | MIT | https://github.com/pypa/setuptools |
| PyInstaller | 6.22.3 | 生成 Windows 可执行文件 / 绿色版 | GPL-2.0-or-later，带“可使用 PyInstaller 打包并分发任意程序”的特别例外（见 `licenses/PyInstaller/COPYING.txt`） | https://pyinstaller.org/ |
| pyinstaller-hooks-contrib | 2026.11 | PyInstaller 钩子 | 详见 `licenses/PyInstaller-hooks-contrib/LICENSE` | https://github.com/pyinstaller/pyinstaller-hooks-contrib |

### 关于 LGPL / GPL 组件的说明

- **PySide6 / Qt** 按 LGPL-3.0 使用。安装包/绿色版是可由用户自行替换或重新构建的独立目录；
  对应的 Qt/PySide6 源码可从 <https://code.qt.io/> 与 PyPI 获取。我们在 `licenses/` 中附上
  LGPL-3.0 全文（`PySide6-LGPL-3.0.txt`）和 Qt 的商业许可证引用文件。
- **pillow-heif 的二进制 wheel** 按其自带说明含 GPLv2 组件（主要来自 libx265 等）。
  因此**再分发安装包/绿色版**时，请保留本声明与 `licenses/`，并遵守 GPLv2 关于提供对应
  源码的义务；第三方源码地址见上表与 `licenses/pillow-heif/LICENSES_bundled.txt`。
  星图自己的源码始终以 MIT 发布，完整公开在本仓库中。
- **rawpy / LibRaw** 的 LibRaw 部分按 LGPL-2.1 或 CDDL 授权；许可证全文在
  `licenses/rawpy/LICENSE.LibRaw`。
- 如果你只需要 MIT 许可的纯源码，不下载/不再分发安装包即可；本仓库的自有代码全部是 MIT。

## 仅构建期使用的工具

- **Inno Setup 6.7.4**（`ISCC.exe`）：只用于生成 `XingTu-Setup-*.exe`，不随安装包运行；
  其自身许可证不适用于星图源代码。本仓库不包含 Inno Setup 的可执行文件；需要重新生成
  安装包时，请从 <https://jrsoftware.org/isinfo.php> 获取。
- PyPI 上各依赖的源码与许可证可在对应项目主页获取。

## 测试样本与截图

- `tests/fixtures/extra/sample_line.dwg`：来自 LibreDWG 测试数据（`test/test-data/2000/Line.dwg`），
  仅用于验证 DWG 读取；版权归原作者，遵循 LibreDWG 项目的许可（GPLv3）。
- `tests/fixtures/extra/sample.psb`：来自 psd-tools 测试数据（`tests/psd_files/2layers.psb`）。
- `tests/fixtures/extra/sample_plan.dxf`：来自 cadkit 示例（MIT OR Apache-2.0）。
- `tests/fixtures/extra/sample.exr`：来自 OpenEXR test images（`MultiResolution/MirrorPattern.exr`，
  Academy Software Foundation openexr-images，BSD-3-Clause）。
- `tests/fixtures/extra/sample.hdr`：由 OpenImageIO 生成的合成 Radiance RGBE 渐变图。
- 其余测试图片/动图/PDF/PSD 样本由 `tests/make_samples.py`、`tests/fixtures/animation/build_fixtures.py`
  等脚本生成，或为自有素材。
- `docs/screenshots/` 中的演示图片由 `tools/make_demo_gallery.py` 生成；截图里的系统界面字体
  使用 Windows 自带的微软雅黑，仓库中**不包含**微软雅黑字体文件。

## 本仓库的 MIT 许可范围

本仓库中由星图项目作者创作的全部源代码、脚本、文档和截图素材（除上述第三方样本、第三方
许可证文本、以及明确标注为第三方的内容外）均以 MIT 许可发布，版权归 “XingTu contributors”。
如果你再分发，请保留 `LICENSE` 和本声明。
